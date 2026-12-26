"""Backend push-to-talk team radio: global key/controller polling, mic recording, and TTS playback.

Supports Windows keyboard keys, XInput controllers (DS4Windows / Steam Input / Xbox), and
WinMM DirectInput joysticks (native PS4 DualShock 4 and steering wheels) without global hooks
or voice activity detection.
"""

import asyncio
import ctypes
import json
import os
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from src.data_loader import USER_DATA_FOLDER
from src.engineer import (
    ChatMessage,
    EngineerError,
    EngineerReply,
    SliderChange,
    ask_engineer,
    has_api_key,
    is_quota_exhausted,
)
from src.interpolator import compute_weighted_baseline
from src.models import GameVersion, Mode, SetupSliders, TrackProfile, Weather
from src.telemetry import TelemetryReader

RADIO_SETTINGS_FILE = USER_DATA_FOLDER / "radio_settings.json"
DEFAULT_VOICE = "en-GB-RyanNeural"
DEFAULT_STT_MODEL = "tiny.en"
STT_PROMPT = (
    "Formula 1 engineer radio: understeer, oversteer, turn 1, turn 9, braking, entry, apex, exit, "
    "straight, top speed, differential, front wing, rear wing, camber, toe, ride height, brake bias, "
    "tyres, soft, medium, hard, inters, wets, pit, box, stint, cliff, safety car, vsc, red flag, "
    "battery, ers, boost, overtake, clipping, rain, wet, pace, race."
)
SAMPLE_RATE_HZ = 16_000
MIN_RECORDING_SECONDS = 0.25
MAX_RECORDING_SECONDS = 20.0
POLL_INTERVAL_SECONDS = 0.025
BIND_TIMEOUT_SECONDS = 10.0

BindingKind = Literal["keyboard", "xinput", "joystick"]
RadioStatus = Literal["off", "idle", "recording", "thinking", "speaking"]


class RadioBinding(BaseModel):
    kind: BindingKind
    code: int
    device_index: int = 0
    label: str


class RadioSettings(BaseModel):
    enabled: bool = False
    binding: RadioBinding | None = None
    mic_index: int | None = None
    voice: str = DEFAULT_VOICE


class AudioDevice(BaseModel):
    index: int
    name: str
    is_default: bool = False


class RadioExchange(BaseModel):
    exchange_id: int
    transcript: str
    reply: str
    changes: list[SliderChange]
    setup_before: SetupSliders
    version: GameVersion
    track_id: str
    mode: Mode


class RadioState(BaseModel):
    status: RadioStatus = "off"
    enabled: bool = False
    binding_label: str | None = None
    pending_transcript: str | None = None
    error: str | None = None
    last_exchange: RadioExchange | None = None


class RadioContext(BaseModel):
    version: GameVersion = "f1_26"
    track_id: str = "spa"
    mode: Mode = "tt"
    weather: Weather = "dry"
    setup: SetupSliders | None = None


def load_radio_settings(path: Path = RADIO_SETTINGS_FILE) -> RadioSettings:
    if not path.exists():
        return RadioSettings()
    try:
        return RadioSettings.model_validate_json(path.read_text(encoding="utf-8"))
    except Exception:
        return RadioSettings()


def save_radio_settings(
    settings: RadioSettings, path: Path = RADIO_SETTINGS_FILE
) -> RadioSettings:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(settings.model_dump(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return settings


# --- Global input polling (Windows Win32 / XInput / WinMM DirectInput) ---

KEYBOARD_KEYS: dict[int, str] = {
    0x05: "Mouse 4",
    0x06: "Mouse 5",
    0x08: "Backspace",
    0x09: "Tab",
    0x0D: "Enter",
    0x14: "Caps Lock",
    0x20: "Space",
    0x21: "Page Up",
    0x22: "Page Down",
    0x23: "End",
    0x24: "Home",
    0x2D: "Insert",
    0x2E: "Delete",
    0xA0: "Left Shift",
    0xA1: "Right Shift",
    0xA2: "Left Ctrl",
    0xA3: "Right Ctrl",
    0xA4: "Left Alt",
    0xA5: "Right Alt",
    **{code: chr(code) for code in range(0x30, 0x3A)},  # 0-9
    **{code: chr(code) for code in range(0x41, 0x5B)},  # A-Z
    **{0x60 + n: f"Numpad {n}" for n in range(10)},
    **{0x70 + n: f"F{n + 1}" for n in range(12)},
}

XINPUT_BUTTONS: dict[int, str] = {
    0x0001: "D-Pad Up",
    0x0002: "D-Pad Down",
    0x0004: "D-Pad Left",
    0x0008: "D-Pad Right",
    0x0010: "Start",
    0x0020: "Back",
    0x0040: "L3",
    0x0080: "R3",
    0x0100: "LB",
    0x0200: "RB",
    0x1000: "A",
    0x2000: "B",
    0x4000: "X",
    0x8000: "Y",
}

JOY_RETURNBUTTONS = 0x00000080
MAX_XINPUT_CONTROLLERS = 4
MAX_WINMM_JOYSTICKS = 16


class _XInputGamepad(ctypes.Structure):
    _fields_ = [
        ("wButtons", ctypes.c_ushort),
        ("bLeftTrigger", ctypes.c_ubyte),
        ("bRightTrigger", ctypes.c_ubyte),
        ("sThumbLX", ctypes.c_short),
        ("sThumbLY", ctypes.c_short),
        ("sThumbRX", ctypes.c_short),
        ("sThumbRY", ctypes.c_short),
    ]


class _XInputState(ctypes.Structure):
    _fields_ = [("dwPacketNumber", ctypes.c_ulong), ("Gamepad", _XInputGamepad)]


class _JoyInfoEx(ctypes.Structure):
    _fields_ = [
        ("dwSize", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("dwXpos", ctypes.c_ulong),
        ("dwYpos", ctypes.c_ulong),
        ("dwZpos", ctypes.c_ulong),
        ("dwRpos", ctypes.c_ulong),
        ("dwUpos", ctypes.c_ulong),
        ("dwVpos", ctypes.c_ulong),
        ("dwButtons", ctypes.c_ulong),
        ("dwButtonNumber", ctypes.c_ulong),
        ("dwPOV", ctypes.c_ulong),
        ("dwReserved1", ctypes.c_ulong),
        ("dwReserved2", ctypes.c_ulong),
    ]


def _load_xinput():
    if sys.platform != "win32":
        return None
    for dll_name in ("xinput1_4.dll", "xinput1_3.dll", "xinput9_1_0.dll"):
        try:
            return ctypes.WinDLL(dll_name)
        except OSError:
            continue
    return None


_XINPUT_DLL = _load_xinput()


def _xinput_buttons(device_index: int) -> int:
    if _XINPUT_DLL is None or not (0 <= device_index < MAX_XINPUT_CONTROLLERS):
        return 0
    state = _XInputState()
    result = _XINPUT_DLL.XInputGetState(device_index, ctypes.byref(state))
    return int(state.Gamepad.wButtons) if result == 0 else 0


def _winmm_buttons(device_index: int) -> int:
    if sys.platform != "win32" or not (0 <= device_index < MAX_WINMM_JOYSTICKS):
        return 0
    info = _JoyInfoEx()
    info.dwSize = ctypes.sizeof(_JoyInfoEx)
    info.dwFlags = JOY_RETURNBUTTONS
    result = ctypes.windll.winmm.joyGetPosEx(device_index, ctypes.byref(info))
    return int(info.dwButtons) if result == 0 else 0


def is_binding_pressed(binding: RadioBinding | None) -> bool:
    """Return True while the configured keyboard key or controller button is held down."""
    if binding is None or sys.platform != "win32":
        return False
    if binding.kind == "keyboard":
        return bool(ctypes.windll.user32.GetAsyncKeyState(binding.code) & 0x8000)
    if binding.kind == "xinput":
        return bool(_xinput_buttons(binding.device_index) & binding.code)
    if binding.kind == "joystick":
        return bool(_winmm_buttons(binding.device_index) & (1 << binding.code))
    return False


def _snapshot_pressed_inputs() -> set[tuple[BindingKind, int, int]]:
    pressed: set[tuple[BindingKind, int, int]] = set()
    if sys.platform != "win32":
        return pressed
    for vk in KEYBOARD_KEYS:
        if ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000:
            pressed.add(("keyboard", 0, vk))
    for index in range(MAX_XINPUT_CONTROLLERS):
        mask = _xinput_buttons(index)
        for bit in XINPUT_BUTTONS:
            if mask & bit:
                pressed.add(("xinput", index, bit))
    for index in range(MAX_WINMM_JOYSTICKS):
        mask = _winmm_buttons(index)
        if mask:
            for bit in range(32):
                if mask & (1 << bit):
                    pressed.add(("joystick", index, bit))
    return pressed


def capture_next_binding(
    timeout_seconds: float = BIND_TIMEOUT_SECONDS,
) -> RadioBinding | None:
    """Wait for the next newly pressed keyboard key, XInput button, or DirectInput/PS4 button."""
    if sys.platform != "win32":
        return None
    initial = _snapshot_pressed_inputs()
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        # Check XInput before WinMM so emulated DualShock 4 controllers get clean button names.
        for index in range(MAX_XINPUT_CONTROLLERS):
            mask = _xinput_buttons(index)
            for bit, name in XINPUT_BUTTONS.items():
                if (mask & bit) and ("xinput", index, bit) not in initial:
                    return RadioBinding(
                        kind="xinput",
                        code=bit,
                        device_index=index,
                        label=f"Controller {name}",
                    )
        for index in range(MAX_WINMM_JOYSTICKS):
            mask = _winmm_buttons(index)
            if mask:
                for bit in range(32):
                    if (mask & (1 << bit)) and ("joystick", index, bit) not in initial:
                        label = f"Controller {index + 1} Button {bit + 1}"
                        return RadioBinding(
                            kind="joystick", code=bit, device_index=index, label=label
                        )
        for vk, name in KEYBOARD_KEYS.items():
            if (ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000) and (
                "keyboard",
                0,
                vk,
            ) not in initial:
                return RadioBinding(
                    kind="keyboard", code=vk, device_index=0, label=name
                )
        time.sleep(POLL_INTERVAL_SECONDS)
    return None


# --- Audio devices, recording, beeps, and TTS playback ---


def list_microphones() -> list[AudioDevice]:
    """Return available microphone input devices from the system default host API."""
    try:
        import sounddevice as sd

        devices = sd.query_devices()
        default_in = (
            sd.default.device[0]
            if isinstance(sd.default.device, (tuple, list))
            else sd.default.device
        )
        default_hostapi = (
            devices[default_in]["hostapi"]
            if isinstance(default_in, int) and default_in >= 0
            else None
        )
    except Exception:
        return []
    result: list[AudioDevice] = []
    seen_names: set[str] = set()
    for index, device in enumerate(devices):
        if device.get("max_input_channels", 0) <= 0:
            continue
        if default_hostapi is not None and device.get("hostapi") != default_hostapi:
            continue
        name = str(device.get("name", "")).strip()
        if not name or name in seen_names:
            continue
        seen_names.add(name)
        result.append(
            AudioDevice(index=index, name=name, is_default=(index == default_in))
        )
    return result


class AudioRecorder:
    """Records 16 kHz mono 16-bit PCM audio only between start() and stop()."""

    def __init__(self) -> None:
        self._stream = None
        self._chunks: list[bytes] = []
        self._started_at = 0.0
        self._lock = threading.Lock()

    def start(self, mic_index: int | None = None) -> None:
        import sounddevice as sd

        with self._lock:
            self._chunks = []

            def callback(indata, frames, time_info, status):
                self._chunks.append(bytes(indata))

            stream = sd.RawInputStream(
                samplerate=SAMPLE_RATE_HZ,
                channels=1,
                dtype="int16",
                device=mic_index,
                callback=callback,
            )
            try:
                stream.start()
            except Exception:
                try:
                    stream.close()
                except Exception:
                    pass
                self._stream = None
                self._started_at = 0.0
                raise
            self._stream = stream
            self._started_at = time.monotonic()

    def elapsed_seconds(self) -> float:
        return time.monotonic() - self._started_at if self._started_at else 0.0

    def stop(self) -> tuple[bytes, float]:
        with self._lock:
            duration = self.elapsed_seconds()
            stream = self._stream
            self._stream = None
            self._started_at = 0.0
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass
            pcm = b"".join(self._chunks)
            self._chunks = []
        return pcm, duration


class LocalTranscriber:
    """Lazy-loads whisper.cpp (pywhispercpp) locally to turn 16 kHz mono PCM into text."""

    def __init__(self, model_name: str = DEFAULT_STT_MODEL) -> None:
        self._model_name = model_name
        self._model = None
        self._lock = threading.Lock()

    def _get_model(self):
        with self._lock:
            if self._model is None:
                from pywhispercpp.model import Model

                self._model = Model(
                    self._model_name,
                    n_threads=min(os.cpu_count() or 4, 6),
                    print_realtime=False,
                    print_progress=False,
                    redirect_whispercpp_logs_to=None,
                )
            return self._model

    def transcribe(self, pcm_bytes: bytes) -> str:
        if not pcm_bytes:
            return ""
        import numpy as np

        audio = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) / 32768.0
        segments = self._get_model().transcribe(
            audio, language="en", no_context=True, initial_prompt=STT_PROMPT
        )
        return " ".join(
            segment.text.strip() for segment in segments if segment.text.strip()
        ).strip()


def _play_tone_sounddevice(frequencies: list[tuple[int, float]]) -> bool:
    try:
        import numpy as np
        import sounddevice as sd

        parts = []
        for freq, duration_s in frequencies:
            t = np.linspace(
                0, duration_s, int(SAMPLE_RATE_HZ * duration_s), False, dtype=np.float32
            )
            parts.append(0.2 * np.sin(2 * np.pi * freq * t))
            parts.append(np.zeros(int(SAMPLE_RATE_HZ * 0.03), dtype=np.float32))
        sd.play(np.concatenate(parts), SAMPLE_RATE_HZ)
        return True
    except Exception:
        return False


def play_beep(kind: Literal["start", "stop", "error"]) -> None:
    tones = (
        [(400, 0.1), (320, 0.12)]
        if kind == "error"
        else [(880 if kind == "start" else 620, 0.07)]
    )
    if _play_tone_sounddevice(tones):
        return
    if sys.platform != "win32":
        return
    try:
        import winsound

        def fallback() -> None:
            for freq, duration_s in tones:
                winsound.Beep(freq, int(duration_s * 1000))
                time.sleep(0.03)

        threading.Thread(target=fallback, daemon=True).start()
    except Exception:
        return


def _synthesize_edge_tts_bytes(text: str, voice: str) -> bytes:
    import edge_tts

    async def collect() -> bytes:
        communicate = edge_tts.Communicate(text, voice)
        chunks: list[bytes] = []
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                chunks.append(chunk["data"])
        return b"".join(chunks)

    return asyncio.run(collect())


def speak_text(text: str, voice: str = DEFAULT_VOICE) -> None:
    """Speak the engineer's reply using edge-tts, decoded in memory with miniaudio and played via sounddevice."""
    cleaned = text.strip()
    if not cleaned:
        return
    try:
        import miniaudio
        import numpy as np
        import sounddevice as sd

        mp3_bytes = _synthesize_edge_tts_bytes(cleaned, voice)
        if not mp3_bytes:
            return
        decoded = miniaudio.decode(
            mp3_bytes,
            output_format=miniaudio.SampleFormat.FLOAT32,
            nchannels=1,
            sample_rate=24_000,
        )
        samples = np.asarray(decoded.samples, dtype=np.float32)
        sd.play(samples, decoded.sample_rate, blocking=True)
    except Exception:
        pass


# --- Radio Controller ---


class RadioController:
    """Coordinates PTT polling, controlled recording, Gemini audio requests, and TTS playback."""

    def __init__(
        self,
        tracks: dict[str, TrackProfile],
        telemetry: TelemetryReader,
        settings_path: Path = RADIO_SETTINGS_FILE,
        is_pressed: Callable[[RadioBinding | None], bool] = is_binding_pressed,
        recorder: AudioRecorder | None = None,
        transcriber: Callable[[bytes], str] | None = None,
        speaker: Callable[[str, str], None] = speak_text,
        beeper: Callable[[Literal["start", "stop", "error"]], None] = play_beep,
        engineer_fn: Callable[..., EngineerReply] = ask_engineer,
        key_available: Callable[[], bool] = has_api_key,
        quota_blocked: Callable[[], bool] = is_quota_exhausted,
    ) -> None:
        self.tracks = tracks
        self.telemetry = telemetry
        self.settings_path = settings_path
        self.settings = load_radio_settings(settings_path)
        self.context = RadioContext()
        self._is_pressed = is_pressed
        self._recorder = recorder or AudioRecorder()
        self._transcriber = transcriber or LocalTranscriber().transcribe
        self._speaker = speaker
        self._beeper = beeper
        self._engineer_fn = engineer_fn
        self._key_available = key_available
        self._quota_blocked = quota_blocked
        self._status: RadioStatus = "off"
        self._error: str | None = None
        self._pending_transcript: str | None = None
        self._exchange_counter = 0
        self._last_exchange: RadioExchange | None = None
        self._history_key: tuple[str, str, str, bool] | None = None
        self._history: list[
            tuple[Literal["driver", "engineer"], str, list[SliderChange]]
        ] = []
        self._task: asyncio.Task | None = None
        self._clip_task: asyncio.Task | None = None
        self._binding_capture_active = False
        self._refresh_idle_status()

    def _is_active(self) -> bool:
        return (
            self.settings.enabled
            and self.settings.binding is not None
            and self._key_available()
            and not self._quota_blocked()
        )

    def _refresh_idle_status(self) -> None:
        if self._status in ("recording", "thinking", "speaking"):
            return
        self._status = "idle" if self._is_active() else "off"

    def get_state(self) -> RadioState:
        self._refresh_idle_status()
        return RadioState(
            status=self._status,
            enabled=self.settings.enabled
            and self._key_available()
            and not self._quota_blocked(),
            binding_label=(
                self.settings.binding.label if self.settings.binding else None
            ),
            pending_transcript=self._pending_transcript,
            error=self._error,
            last_exchange=self._last_exchange,
        )

    def clear_quota_error(self) -> None:
        if self._error == "rate_limited":
            self._error = None
        self._refresh_idle_status()

    def update_settings(self, settings: RadioSettings) -> RadioSettings:
        if settings.enabled and not self._key_available():
            settings = settings.model_copy(update={"enabled": False})
        self.settings = save_radio_settings(settings, self.settings_path)
        self._error = None
        self._refresh_idle_status()
        return self.settings

    def update_context(self, context: RadioContext) -> None:
        self.context = context

    def record_exchange(
        self,
        version: GameVersion,
        track_id: str,
        mode: Mode,
        messages: list[ChatMessage],
        reply: EngineerReply,
        is_race: bool = False,
    ) -> None:
        """Keep typed engineer chat synced into radio history for voice follow-ups."""
        self._history_key = (version, track_id, mode, is_race)
        self._history = [
            (message.role, message.text, []) for message in messages[-17:]
        ] + [("engineer", reply.reply, reply.changes)]

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._poll_loop())

    async def stop(self) -> None:
        for task in (self._task, self._clip_task):
            if task is not None and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        self._task = None
        self._clip_task = None

    def _resolve_active_context(
        self,
    ) -> tuple[GameVersion, str, Mode, Weather, SetupSliders, bool]:
        """Use live telemetry when available, otherwise fall back to the UI's active context."""
        t = self.telemetry
        version = t.version or self.context.version
        track_id = (
            t.track_id
            if (t.track_id and t.track_id in self.tracks)
            else self.context.track_id
        )
        if track_id not in self.tracks:
            track_id = next(iter(self.tracks))
        mode = self.context.mode
        weather = self.context.weather
        baseline = compute_weighted_baseline(
            self.tracks, track_id, version, mode, weather
        )
        setup = t.setup or self.context.setup or baseline.sliders
        use_telemetry = bool(
            t.version == version
            and (
                t.track_id == track_id
                or (t.track_id is None and self.tracks[track_id].is_mod)
            )
        )
        return version, track_id, mode, weather, setup, use_telemetry

    async def handle_audio_clip(self, pcm_bytes: bytes) -> RadioExchange | None:
        """Transcribe recorded PCM locally, send text to the engineer, publish, and speak the reply."""
        if not pcm_bytes:
            self._status = "idle" if self._is_active() else "off"
            return None
        self._status = "thinking"
        self._error = None
        try:
            transcript = (await asyncio.to_thread(self._transcriber, pcm_bytes)).strip()
        except Exception:
            self._error = "stt_failed"
            self._status = "idle" if self._is_active() else "off"
            return None
        if not transcript:
            self._status = "idle" if self._is_active() else "off"
            return None

        transcript = transcript[:2000]
        self._pending_transcript = transcript
        try:
            version, track_id, mode, weather, setup, use_telemetry = (
                self._resolve_active_context()
            )
            race_state = self.telemetry.build_race_state() if use_telemetry else None
            session_key = (version, track_id, mode, race_state is not None)
            if self._history_key != session_key:
                self._history_key = session_key
                self._history = []
            baseline = compute_weighted_baseline(
                self.tracks, track_id, version, mode, weather
            )
            summary = (
                (self.telemetry.summary or self.telemetry.live.summary)
                if use_telemetry
                else None
            )
            lap_tables = (
                self.telemetry.measure_laps(track_id) if use_telemetry else None
            )
            messages = [
                ChatMessage(
                    role=role,
                    text=(
                        text
                        + "".join(
                            f" [{change.slider}: {change.value}"
                            f"{', set' if getattr(setup, change.slider) == change.value else ', not set'}]"
                            for change in changes
                        )
                    )[:2000],
                )
                for role, text, changes in self._history[-18:]
            ] + [ChatMessage(role="driver", text=transcript)]
            if race_state is not None:
                reply = await asyncio.to_thread(
                    self._engineer_fn,
                    messages,
                    self.tracks[track_id],
                    baseline,
                    setup,
                    summary,
                    lap_tables,
                    race_state=race_state,
                )
            else:
                reply = await asyncio.to_thread(
                    self._engineer_fn,
                    messages,
                    self.tracks[track_id],
                    baseline,
                    setup,
                    summary,
                    lap_tables,
                )
        except EngineerError as error:
            self._pending_transcript = None
            self._error = error.code
            if error.code == "rate_limited":
                self._beeper("error")
                self._status = "off"
            else:
                self._status = "idle" if self._is_active() else "off"
            return None
        except Exception:
            self._pending_transcript = None
            self._error = "failed"
            self._status = "idle" if self._is_active() else "off"
            return None

        self._history.append(("driver", transcript, []))
        self._history.append(("engineer", reply.reply, reply.changes))
        self._exchange_counter += 1
        exchange = RadioExchange(
            exchange_id=self._exchange_counter,
            transcript=transcript,
            reply=reply.reply,
            changes=reply.changes,
            setup_before=setup,
            version=version,
            track_id=track_id,
            mode=mode,
        )
        self._last_exchange = exchange
        self._pending_transcript = None
        self._status = "speaking"
        try:
            await asyncio.to_thread(self._speaker, reply.reply, self.settings.voice)
        finally:
            self._status = "idle" if self._is_active() else "off"
        return exchange

    async def toggle_recording(self) -> RadioState:
        """Toggle recording on/off (used by both the global radio button and the Engineer mic button)."""
        if self._status in ("thinking", "speaking"):
            return self.get_state()
        if self._status == "recording":
            pcm_bytes, duration = self._recorder.stop()
            self._beeper("stop")
            if duration >= MIN_RECORDING_SECONDS and pcm_bytes:
                self._status = "thinking"
                self._clip_task = asyncio.create_task(self.handle_audio_clip(pcm_bytes))
            else:
                self._status = "idle" if self._is_active() else "off"
            return self.get_state()

        if not self._key_available() or self._quota_blocked():
            return self.get_state()
        try:
            try:
                self._recorder.start(self.settings.mic_index)
            except Exception:
                if self.settings.mic_index is None:
                    raise
                self._recorder.start(None)
            self._beeper("start")
            self._status = "recording"
            self._error = None
        except Exception:
            self._beeper("error")
            self._error = "mic_unavailable"
            self._status = "idle" if self._is_active() else "off"
        return self.get_state()

    async def _poll_loop(self) -> None:
        was_pressed = False
        while True:
            await asyncio.sleep(POLL_INTERVAL_SECONDS)
            if (
                self._status == "recording"
                and self._recorder.elapsed_seconds() >= MAX_RECORDING_SECONDS
            ):
                await self.toggle_recording()
                continue

            if self._binding_capture_active or not self._is_active():
                was_pressed = False
                self._refresh_idle_status()
                continue

            pressed = self._is_pressed(self.settings.binding)
            if (
                pressed
                and not was_pressed
                and self._status not in ("thinking", "speaking")
            ):
                await self.toggle_recording()
            was_pressed = pressed
