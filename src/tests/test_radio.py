"""Backend push-to-talk radio tests (no Gemini calls, no audio hardware or Whisper download)."""

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import engineer, main
from src.data_loader import load_all_tracks
from src.engineer import ChatMessage, EngineerReply
from src.radio import (
    AudioDevice,
    RadioBinding,
    RadioContext,
    RadioController,
    RadioSettings,
    load_radio_settings,
    save_radio_settings,
)
from src.telemetry import TelemetryReader
from src.tests.helpers import CONDITIONS, ApiTestCase, FakeGemini


class RadioUnitTest(unittest.TestCase):
    def setUp(self):
        self.tracks = load_all_tracks()
        self.telemetry = TelemetryReader(self.tracks)

    def test_settings_default_disabled_and_roundtrip(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "radio_settings.json"
            default = load_radio_settings(path)
            self.assertFalse(default.enabled)
            self.assertIsNone(default.binding)

            saved = RadioSettings(
                enabled=True,
                binding=RadioBinding(
                    kind="joystick",
                    code=4,
                    device_index=0,
                    label="Controller 1 Button 5",
                ),
                mic_index=2,
            )
            save_radio_settings(saved, path)
            reloaded = load_radio_settings(path)
            self.assertEqual(reloaded, saved)

    def test_radio_stays_disabled_without_api_key(self):
        with tempfile.TemporaryDirectory() as folder:
            controller = RadioController(
                self.tracks,
                self.telemetry,
                settings_path=Path(folder) / "radio_settings.json",
                key_available=lambda: False,
            )
            updated = controller.update_settings(
                RadioSettings(
                    enabled=True,
                    binding=RadioBinding(kind="keyboard", code=0x56, label="V"),
                )
            )
            self.assertFalse(updated.enabled)
            self.assertEqual(controller.get_state().status, "off")

    def test_empty_transcript_skips_gemini_and_tts(self):
        called = False

        def unexpected_engineer(*args, **kwargs):
            nonlocal called
            called = True
            raise AssertionError("Gemini should not be called for empty speech")

        with tempfile.TemporaryDirectory() as folder:
            controller = RadioController(
                self.tracks,
                self.telemetry,
                settings_path=Path(folder) / "radio_settings.json",
                transcriber=lambda pcm: "   ",
                engineer_fn=unexpected_engineer,
                key_available=lambda: True,
            )
            controller.update_settings(
                RadioSettings(
                    enabled=True,
                    binding=RadioBinding(
                        kind="xinput",
                        code=0x0100,
                        device_index=0,
                        label="Controller LB",
                    ),
                )
            )
            exchange = asyncio.run(controller.handle_audio_clip(b"\x01\x00" * 160))
            self.assertIsNone(exchange)
            self.assertFalse(called)
            self.assertEqual(controller.get_state().status, "idle")

    def test_local_stt_filters_context_publishes_transcript_and_speaks(self):
        spoken: list[tuple[str, str]] = []
        fake = FakeGemini(
            {
                "reply": "Try braking earlier in turn 9.",
                "changes": [
                    {
                        "slider": "front_wing",
                        "direction": "higher",
                        "size": "medium",
                        "reason": "understeer",
                    },
                ],
            }
        )

        seen_pending: list[str | None] = []

        def fake_engineer(*args, **kwargs):
            seen_pending.append(controller.get_state().pending_transcript)
            return engineer.ask_engineer(*args, client=fake, **kwargs)

        with tempfile.TemporaryDirectory() as folder:
            controller = RadioController(
                self.tracks,
                self.telemetry,
                settings_path=Path(folder) / "radio_settings.json",
                transcriber=lambda pcm: "Understeer in turn 9",
                speaker=lambda text, voice: spoken.append((text, voice)),
                engineer_fn=fake_engineer,
                key_available=lambda: True,
            )
            controller.update_settings(
                RadioSettings(
                    enabled=True,
                    binding=RadioBinding(
                        kind="xinput",
                        code=0x0100,
                        device_index=0,
                        label="Controller LB",
                    ),
                )
            )
            controller.update_context(RadioContext(**CONDITIONS))

            exchange = asyncio.run(controller.handle_audio_clip(b"\x01\x00" * 160))
            self.assertIsNotNone(exchange)
            assert exchange is not None
            self.assertEqual(exchange.exchange_id, 1)
            self.assertEqual(exchange.transcript, "Understeer in turn 9")
            self.assertEqual(exchange.reply, "Try braking earlier in turn 9.")
            self.assertEqual(len(exchange.changes), 1)
            self.assertEqual(
                spoken, [("Try braking earlier in turn 9.", "en-GB-RyanNeural")]
            )
            # Confirm Gemini received text only and filtered turns around turn 9.
            instructions = fake.request["config"].system_instruction
            self.assertIn("\n9,3140,slow,left,", instructions)
            self.assertNotIn("\n1,", instructions)
            self.assertEqual(
                fake.request["contents"][-1].parts[0].text, "Understeer in turn 9"
            )
            self.assertEqual(seen_pending, ["Understeer in turn 9"])
            self.assertIsNone(controller.get_state().pending_transcript)

    def test_rate_limit_disables_radio_and_beeps_error(self):
        beeps: list[str] = []
        blocked = {"flag": False}

        def quota_engineer(*args, **kwargs):
            blocked["flag"] = True
            raise engineer.EngineerError("rate_limited")

        with tempfile.TemporaryDirectory() as folder:
            controller = RadioController(
                self.tracks,
                self.telemetry,
                settings_path=Path(folder) / "radio_settings.json",
                transcriber=lambda pcm: "Understeer everywhere",
                beeper=lambda kind: beeps.append(kind),
                engineer_fn=quota_engineer,
                key_available=lambda: True,
                quota_blocked=lambda: blocked["flag"],
            )
            controller.update_settings(
                RadioSettings(
                    enabled=True,
                    binding=RadioBinding(
                        kind="xinput",
                        code=0x0100,
                        device_index=0,
                        label="Controller LB",
                    ),
                )
            )
            exchange = asyncio.run(controller.handle_audio_clip(b"\x01\x00" * 160))
            self.assertIsNone(exchange)
            self.assertEqual(beeps, ["error"])
            state = controller.get_state()
            self.assertEqual(state.status, "off")
            self.assertFalse(state.enabled)
            self.assertEqual(state.error, "rate_limited")

    def test_typed_exchange_syncs_history_for_voice_followup(self):
        seen_messages: list[list[ChatMessage]] = []

        def fake_engineer(messages, track, baseline, setup, summary, lap_tables):
            seen_messages.append(messages)
            return EngineerReply(reply="Keep front wing.", changes=[])

        with tempfile.TemporaryDirectory() as folder:
            controller = RadioController(
                main.tracks,
                TelemetryReader(main.tracks),
                settings_path=Path(folder) / "radio_settings.json",
                transcriber=lambda pcm: "What about turn 3?",
                speaker=lambda text, voice: None,
                beeper=lambda kind: None,
                engineer_fn=fake_engineer,
                key_available=lambda: True,
            )
            controller.update_context(
                RadioContext(version="f1_26", track_id="spa", mode="tt", weather="dry")
            )
            controller.record_exchange(
                "f1_26",
                "spa",
                "tt",
                [ChatMessage(role="driver", text="Understeer in fast corners")],
                EngineerReply(reply="Lower rear wing.", changes=[]),
            )
            asyncio.run(controller.handle_audio_clip(b"\x01\x00" * 160))
            self.assertEqual(len(seen_messages), 1)
            self.assertEqual(
                [m.text for m in seen_messages[0]],
                [
                    "Understeer in fast corners",
                    "Lower rear wing.",
                    "What about turn 3?",
                ],
            )

    def test_long_transcript_is_truncated_and_never_locks_radio(self):
        seen_texts: list[str] = []

        def fake_engineer(messages, track, baseline, setup, summary, lap_tables):
            seen_texts.append(messages[-1].text)
            return EngineerReply(reply="Copy that.", changes=[])

        with tempfile.TemporaryDirectory() as folder:
            controller = RadioController(
                main.tracks,
                TelemetryReader(main.tracks),
                settings_path=Path(folder) / "radio_settings.json",
                transcriber=lambda pcm: "understeer " * 400,
                speaker=lambda text, voice: None,
                beeper=lambda kind: None,
                engineer_fn=fake_engineer,
                key_available=lambda: True,
            )
            exchange = asyncio.run(controller.handle_audio_clip(b"\x01\x00" * 160))
            self.assertIsNotNone(exchange)
            self.assertEqual(len(seen_texts[0]), 2000)
            self.assertEqual(controller.get_state().status, "off")
            self.assertIsNone(controller.get_state().pending_transcript)

    def test_toggle_recording_falls_back_to_default_mic(self):
        attempts: list[int | None] = []
        beeps: list[str] = []

        class FallbackRecorder:
            def start(self, mic_index=None):
                attempts.append(mic_index)
                if mic_index is not None:
                    raise RuntimeError("unplugged")

            def elapsed_seconds(self):
                return 0.0

            def stop(self):
                return b"", 0.0

        with tempfile.TemporaryDirectory() as folder:
            controller = RadioController(
                main.tracks,
                TelemetryReader(main.tracks),
                settings_path=Path(folder) / "radio_settings.json",
                recorder=FallbackRecorder(),
                beeper=beeps.append,
                key_available=lambda: True,
            )
            controller.update_settings(RadioSettings(enabled=True, mic_index=7))
            state = asyncio.run(controller.toggle_recording())
            self.assertEqual(attempts, [7, None])
            self.assertEqual(beeps, ["start"])
            self.assertEqual(state.status, "recording")

    def test_radio_uses_race_engineer_during_live_race(self):
        from src.race_analysis import RaceState, TyreSummary

        fake = FakeGemini({"reply": "Box this lap for fresh mediums."})
        race_state = RaceState(
            current_lap=12,
            total_laps=20,
            safety_car="sc",
            weather_now="clear",
            tyres=TyreSummary(
                compound="soft",
                age_laps=12,
                max_wear_percent=66.0,
                wear_per_wheel=[66.0, 55.0, 48.0, 46.0],
                wear_per_lap_percent=5.4,
            ),
        )
        self.telemetry.version = "f1_26"
        self.telemetry.track_id = "silverstone"
        self.telemetry.is_race_session = True

        with tempfile.TemporaryDirectory() as folder:
            controller = RadioController(
                self.tracks,
                self.telemetry,
                settings_path=Path(folder) / "radio_settings.json",
                transcriber=lambda pcm: "Should I pit under safety car?",
                speaker=lambda text, voice: None,
                beeper=lambda kind: None,
                engineer_fn=lambda *args, **kwargs: engineer.ask_engineer(
                    *args, client=fake, **kwargs
                ),
                key_available=lambda: True,
            )
            controller.update_context(
                RadioContext(
                    version="f1_26", track_id="silverstone", mode="tt", weather="dry"
                )
            )
            with patch.object(
                self.telemetry, "build_race_state", return_value=race_state
            ):
                exchange = asyncio.run(controller.handle_audio_clip(b"\x01\x00" * 160))
            self.assertIsNotNone(exchange)
            assert exchange is not None
            self.assertEqual(exchange.changes, [])
            self.assertIn("Box this lap", exchange.reply)
            instructions = fake.request["config"].system_instruction
            self.assertIn("Parc ferme is active during a race", instructions)
            self.assertIn('"safety_car": "sc"', instructions)


class RadioApiTest(ApiTestCase):
    def test_radio_endpoints_and_bind(self):
        fake_binding = RadioBinding(
            kind="joystick", code=5, device_index=0, label="Controller 1 Button 6"
        )
        fake_devices = [AudioDevice(index=1, name="USB Mic", is_default=True)]
        with tempfile.TemporaryDirectory() as folder:
            temp_controller = RadioController(
                main.tracks,
                main.telemetry,
                settings_path=Path(folder) / "radio_settings.json",
                key_available=lambda: True,
            )
            with patch.object(main, "radio", temp_controller), patch.object(
                main, "list_microphones", return_value=fake_devices
            ), patch.object(main, "capture_next_binding", return_value=fake_binding):
                initial = self.client.get("/api/radio")
                self.assertEqual(initial.status_code, 200)
                self.assertFalse(initial.json()["settings"]["enabled"])
                self.assertEqual(initial.json()["devices"][0]["name"], "USB Mic")

                bound = self.client.post("/api/radio/bind")
                self.assertEqual(bound.status_code, 200)
                self.assertEqual(
                    bound.json()["binding"]["label"], "Controller 1 Button 6"
                )

                updated = self.client.put(
                    "/api/radio/settings",
                    json={
                        "enabled": True,
                        "binding": fake_binding.model_dump(),
                        "mic_index": 1,
                        "voice": "en-GB-RyanNeural",
                    },
                )
                self.assertEqual(updated.status_code, 200)
                self.assertTrue(updated.json()["settings"]["enabled"])
                self.assertEqual(updated.json()["state"]["status"], "idle")

                ctx = self.client.post("/api/radio/context", json=CONDITIONS)
                self.assertEqual(ctx.status_code, 200)

    def test_click_to_talk_toggle_starts_and_stops_recording(self):
        class FakeRecorder:
            def __init__(self):
                self.started = False

            def start(self, mic_index=None):
                self.started = True

            def elapsed_seconds(self):
                return 1.0

            def stop(self):
                self.started = False
                return b"\x01\x00" * 160, 1.0

        fake = FakeGemini({"reply": "More front wing.", "changes": []})
        with tempfile.TemporaryDirectory() as folder:
            temp_controller = RadioController(
                main.tracks,
                main.telemetry,
                settings_path=Path(folder) / "radio_settings.json",
                recorder=FakeRecorder(),
                transcriber=lambda pcm: "Understeer",
                speaker=lambda text, voice: None,
                beeper=lambda kind: None,
                engineer_fn=lambda *args, **kwargs: engineer.ask_engineer(
                    *args, client=fake, **kwargs
                ),
                key_available=lambda: True,
            )
            with patch.object(main, "radio", temp_controller):
                started = self.client.post("/api/radio/toggle")
                self.assertEqual(started.status_code, 200)
                self.assertEqual(started.json()["status"], "recording")

                stopped = self.client.post("/api/radio/toggle")
                self.assertEqual(stopped.status_code, 200)
                self.assertEqual(stopped.json()["status"], "thinking")


if __name__ == "__main__":
    unittest.main()
