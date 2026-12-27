"""The race engineer, always with a fake Gemini client."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from google.genai import errors

from src import engineer, main
from src.ers_f1_25 import compute_ers_advice_f1_25
from src.ers_f1_26 import compute_ers_advice_f1_26
from src.models import CHANGE_SIZES, CHANGE_STEPS, SLIDERS, ErsTracePoint, move_slider
from src.race_analysis import (
    RaceLapPoint,
    RaceState,
    RaceTurnMetric,
    TyreSummary,
    WeatherStep,
)
from src.tests.helpers import CONDITIONS, ApiTestCase, FakeGemini


class EngineerTest(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.setup_values = self.client.post(
            "/api/interpolate", json=CONDITIONS
        ).json()["sliders"]

    def ask(self, fake, text="The rear steps out"):
        with patch.object(engineer, "create_client", return_value=fake):
            return self.client.post(
                "/api/engineer",
                json={
                    **CONDITIONS,
                    "setup": self.setup_values,
                    "messages": [{"role": "driver", "text": text}],
                },
            )

    def test_engineer_values_are_forced_into_the_limits(self):
        fake = FakeGemini(
            {
                "reply": "More rear wing.",
                "changes": [
                    {
                        "slider": "rear_wing",
                        "direction": "higher",
                        "size": "large",
                        "reason": "a",
                    },
                    {
                        "slider": "rear_wing",
                        "direction": "lower",
                        "size": "small",
                        "reason": "repeated",
                    },
                    {
                        "slider": "front_camber",
                        "direction": "lower",
                        "size": "small",
                        "reason": "already at the limit",
                    },
                ],
            }
        )
        self.setup_values |= {"rear_wing": 48, "front_camber": -3.5}
        answer = self.ask(fake).json()
        self.assertEqual(
            [(change["slider"], change["value"]) for change in answer["changes"]],
            [("rear_wing", 50)],
        )
        instructions = fake.request["config"].system_instruction
        self.assertIn("F1 26 Tuning Guide", instructions)
        self.assertNotIn("# F1 25 Tuning Guide", instructions)
        self.assertIn("\n9,3140,slow,left,", instructions)  # the turns of Sepang
        self.assertNotIn("Segments of the track:", instructions)
        self.assertIn("Turns, laps of the driver:\nNot available.", instructions)
        self.assertNotIn("Earlier setups tried in this session:", instructions)
        self.assertNotIn('"race_reference_setup"', instructions)
        self.assertNotIn('"wet_reference_setup"', instructions)

    def test_context_is_filtered_to_the_question(self):
        fake_turn = FakeGemini(
            {"reply": "Try braking earlier in turn 9.", "changes": []}
        )
        self.ask(fake_turn, "Understeer in turn 9")
        turn_prompt = fake_turn.request["config"].system_instruction
        self.assertIn("\n9,3140,slow,left,", turn_prompt)
        self.assertIn("\n8,", turn_prompt)
        self.assertIn("\n10,", turn_prompt)
        self.assertNotIn("\n1,", turn_prompt)

        fake_straight = FakeGemini({"reply": "Lower wings.", "changes": []})
        self.ask(fake_straight, "It is slow on the straights")
        self.assertIn("\n14-15,", fake_straight.request["config"].system_instruction)

        fake_rain = FakeGemini({"reply": "Add wing for rain.", "changes": []})
        self.ask(fake_rain, "Adapt this setup for rain and race pace")
        rain_prompt = fake_rain.request["config"].system_instruction
        self.assertIn('"race_reference_setup"', rain_prompt)
        self.assertIn('"wet_reference_setup"', rain_prompt)

        # Asking about the whole lap after mentioning turn 9 should not stay locked on turn 9.
        self.setup_values |= {"front_wing": 50, "front_camber": -3.5}
        fake_followup = FakeGemini({"reply": "Soften front ARB.", "changes": []})
        with patch.object(engineer, "create_client", return_value=fake_followup):
            self.client.post(
                "/api/engineer",
                json={
                    **CONDITIONS,
                    "setup": self.setup_values,
                    "messages": [
                        {"role": "driver", "text": "Understeer in turn 9"},
                        {"role": "engineer", "text": "Brake earlier."},
                        {"role": "driver", "text": "What about the rest of the lap?"},
                    ],
                },
            )
        followup_prompt = fake_followup.request["config"].system_instruction
        self.assertIn("\n1,", followup_prompt)
        self.assertIn(
            '"sliders_at_max_cannot_go_higher": ["front_wing"', followup_prompt
        )
        self.assertIn('"front_camber"', followup_prompt)

    def test_size_of_a_change_decides_the_steps(self):
        self.assertEqual(
            [move_slider("front_wing", 30, 1, size) for size in CHANGE_SIZES],
            [32, 34, 37],
        )
        self.assertEqual(
            [move_slider("diff_on_throttle", 80, -1, size) for size in CHANGE_SIZES],
            [75, 65, 55],
        )
        self.assertEqual(move_slider("rl_pressure", 22.0, 1, "medium"), 22.5)
        self.assertEqual(set(CHANGE_STEPS), set(SLIDERS))

    def test_engineer_problems_have_clear_codes(self):
        def api_error(code):
            return errors.APIError(code, {"error": {"message": "x", "status": "x"}})

        for problem, expected in (
            (api_error(429), "rate_limited"),
            (api_error(403), "invalid_key"),
            (api_error(500), "failed"),
            (OSError(), "failed"),
        ):
            answer = self.ask(FakeGemini(error=problem))
            self.assertEqual(
                (answer.status_code, answer.json()["detail"]), (503, expected)
            )

    def test_missing_key_is_reported(self):
        with patch.dict("os.environ", {"GEMINI_API_KEY": ""}):
            answer = self.client.post(
                "/api/engineer",
                json={
                    **CONDITIONS,
                    "setup": self.setup_values,
                    "messages": [{"role": "driver", "text": "Hello"}],
                },
            )
        self.assertEqual(answer.json()["detail"], "missing_key")

    def test_key_is_checked_without_spending_tokens(self):
        def check(error=None):
            def get(model):
                if error:
                    raise error

            client = SimpleNamespace(models=SimpleNamespace(get=get))
            with patch.dict("os.environ", {"GEMINI_API_KEY": "x"}), patch.object(
                engineer, "create_client", return_value=client
            ):
                return self.client.get("/api/engineer").json()["key"]

        refused = errors.APIError(
            400, {"error": {"message": "API key not valid.", "status": "x"}}
        )
        busy = errors.APIError(500, {"error": {"message": "x", "status": "x"}})
        self.assertEqual(
            [check(), check(refused), check(busy), check(OSError())],
            ["valid", "invalid", "unverified", "unverified"],
        )
        with patch.dict("os.environ", {"GEMINI_API_KEY": ""}):
            self.assertEqual(self.client.get("/api/engineer").json()["key"], "missing")

    def test_fenced_json_and_hallucinated_sliders_are_handled_safely(self):
        raw = SimpleNamespace(
            models=SimpleNamespace(
                generate_content=lambda **_: SimpleNamespace(
                    text='```json\n{"reply": "More front wing.", "changes": ['
                    '{"slider": "front_wing", "direction": "higher", "size": "small", "reason": "turn-in"},'
                    '{"slider": "nonexistent_slider", "direction": "higher", "size": "small", "reason": "bad"}]}\n```'
                )
            )
        )
        answer = self.ask(raw).json()
        self.assertEqual(answer["reply"], "More front wing.")
        self.assertEqual(
            [change["slider"] for change in answer["changes"]], ["front_wing"]
        )

    def test_quota_exhausted_flag_sets_on_rate_limit_and_resets_on_recheck(self):
        quota_error = errors.APIError(
            429,
            {"error": {"message": "Quota exceeded", "status": "RESOURCE_EXHAUSTED"}},
        )
        answer = self.ask(FakeGemini(error=quota_error))
        self.assertEqual(
            (answer.status_code, answer.json()["detail"]), (503, "rate_limited")
        )
        self.assertTrue(engineer.is_quota_exhausted())

        # Reopening the app calls GET /api/engineer, which resets the flag and re-checks availability.
        ok_client = SimpleNamespace(models=SimpleNamespace(get=lambda model: None))
        with patch.dict("os.environ", {"GEMINI_API_KEY": "x"}), patch.object(
            engineer, "create_client", return_value=ok_client
        ):
            self.assertEqual(self.client.get("/api/engineer").json()["key"], "valid")
        self.assertFalse(engineer.is_quota_exhausted())

    def test_retries_when_all_proposed_sliders_are_at_limits(self):
        replies = iter(
            [
                '{"reply": "Increase front wing.", "changes": [{"slider": "front_wing", "direction": "higher", "size": "medium", "reason": "grip"}]}',
                '{"reply": "Soften front ARB instead.", "changes": [{"slider": "front_arb", "direction": "lower", "size": "medium", "reason": "grip"}]}',
            ]
        )
        fake = SimpleNamespace(
            models=SimpleNamespace(
                generate_content=lambda **_: SimpleNamespace(text=next(replies))
            )
        )
        self.setup_values |= {"front_wing": 50, "front_arb": 18}
        answer = self.ask(fake, "Understeer in fast corners").json()
        self.assertEqual(answer["reply"], "Soften front ARB instead.")
        self.assertEqual([c["slider"] for c in answer["changes"]], ["front_arb"])

    def test_falls_back_through_3_5_flash_to_flash_lite_on_rate_limits(self):
        engineer.rate_limited_models.clear()
        engineer.quota_exhausted = False
        seen_models: list[str] = []

        def generate_content(model, **kwargs):
            seen_models.append(model)
            if model in (engineer.DEFAULT_MODEL, engineer.MID_FALLBACK_MODEL):
                raise errors.APIError(
                    429,
                    {
                        "error": {
                            "message": "Quota exceeded",
                            "status": "RESOURCE_EXHAUSTED",
                        }
                    },
                )
            return SimpleNamespace(text='{"reply": "Fallback worked.", "changes": []}')

        fake = SimpleNamespace(
            models=SimpleNamespace(generate_content=generate_content)
        )
        answer = self.ask(fake, "Understeer in turn 7").json()
        self.assertEqual(answer["reply"], "Fallback worked.")
        self.assertEqual(
            seen_models,
            [
                engineer.DEFAULT_MODEL,
                engineer.MID_FALLBACK_MODEL,
                engineer.FALLBACK_MODEL,
            ],
        )
        self.assertFalse(engineer.is_quota_exhausted())
        engineer.rate_limited_models.clear()

    def test_check_key_falls_back_through_model_chain_on_rate_limit(self):
        seen_models: list[str] = []

        def get_model_info(model):
            seen_models.append(model)
            if model == engineer.DEFAULT_MODEL:
                raise errors.APIError(
                    429,
                    {
                        "error": {
                            "message": "Quota exceeded",
                            "status": "RESOURCE_EXHAUSTED",
                        }
                    },
                )
            return SimpleNamespace(name=model)

        fake = SimpleNamespace(models=SimpleNamespace(get=get_model_info))
        with patch.object(engineer, "has_api_key", return_value=True), patch.object(
            engineer, "create_client", return_value=fake
        ):
            state = engineer.check_key()
        self.assertEqual(state, "valid")
        self.assertEqual(
            seen_models, [engineer.DEFAULT_MODEL, engineer.MID_FALLBACK_MODEL]
        )
        self.assertIn(engineer.DEFAULT_MODEL, engineer.rate_limited_models)
        self.assertFalse(engineer.is_quota_exhausted())
        engineer.rate_limited_models.clear()

    def test_race_engineer_uses_race_prompt_forbids_changes_and_includes_live_state(
        self,
    ):
        silverstone = main.tracks["silverstone"]
        ers_26 = compute_ers_advice_f1_26(
            store_percent=42.0,
            deploy_mode="medium",
            harvested_mj=4.5,
            deployed_mj=4.4,
            current_lap=10,
            total_laps=20,
            track=silverstone,
            harvest_limit_mj=8.0,
            harvested_last_lap_mj=7.2,
            deployed_last_lap_mj=7.1,
            min_store_last_lap_percent=28.0,
            net_last_lap_percent=-1.5,
            clipping_distance_last_lap_m=240,
            last_lap_trace=[
                ErsTracePoint(progress=0.10, store_percent=65.0, clipping=False),
                ErsTracePoint(progress=0.70, store_percent=36.0, clipping=True),
                ErsTracePoint(progress=0.72, store_percent=38.0, clipping=True),
            ],
        )
        race_state = RaceState(
            current_lap=10,
            total_laps=20,
            safety_car="none",
            weather_now="overcast",
            rain_forecast=[
                WeatherStep(time_offset_min=5, weather="overcast", rain_percent=25),
                WeatherStep(time_offset_min=10, weather="light_rain", rain_percent=75),
            ],
            ers=ers_26,
            tyres=TyreSummary(
                compound="medium",
                age_laps=10,
                max_wear_percent=54.0,
                wear_per_wheel=[54.0, 44.0, 38.0, 35.0],
                wear_per_lap_percent=5.2,
            ),
            lap_history=[
                RaceLapPoint(
                    lap_number=8,
                    time_s=90.1,
                    max_wear_percent=43.0,
                    compound="medium",
                    is_clean=True,
                    stint=1,
                ),
                RaceLapPoint(
                    lap_number=9,
                    time_s=90.4,
                    max_wear_percent=48.5,
                    compound="medium",
                    is_clean=True,
                    stint=1,
                ),
                RaceLapPoint(
                    lap_number=10,
                    time_s=90.8,
                    max_wear_percent=54.0,
                    compound="medium",
                    is_clean=True,
                    stint=1,
                ),
            ],
            turn_metrics=[
                RaceTurnMetric(
                    turn="9",
                    time_loss_s=0.32,
                    wear_delta_percent=0.45,
                    apex_speed_kmh=250,
                ),
                RaceTurnMetric(
                    turn="15",
                    time_loss_s=0.18,
                    wear_delta_percent=0.38,
                    apex_speed_kmh=135,
                ),
            ],
        )
        fake = FakeGemini(
            {"reply": "Stay out for three laps until the rain arrives at lap 13."}
        )
        silverstone_setup = self.client.post(
            "/api/interpolate",
            json={
                "version": "f1_26",
                "track_id": "silverstone",
                "mode": "race",
                "weather": "dry",
            },
        ).json()["sliders"]

        with patch.object(engineer, "create_client", return_value=fake), patch.object(
            main.telemetry, "build_race_state", return_value=race_state
        ):
            response = self.client.post(
                "/api/engineer",
                json={
                    "version": "f1_26",
                    "track_id": "silverstone",
                    "mode": "race",
                    "weather": "dry",
                    "setup": silverstone_setup,
                    "use_telemetry": True,
                    "messages": [{"role": "driver", "text": "When should I box?"}],
                },
            )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["changes"], [])
        self.assertIn("rain arrives", body["reply"])

        instructions = fake.request["config"].system_instruction
        self.assertIn("Parc ferme is active during a race", instructions)
        self.assertNotIn("F1 26 Tuning Guide", instructions)
        self.assertNotIn("base_setup_from_fast_drivers", instructions)
        self.assertIn('"wear_per_lap_pct": 5.2', instructions)
        self.assertIn('"rain_pct": 75', instructions)
        self.assertIn('"clipping_corners": ["T14"]', instructions)
        self.assertIn("Key corners in this race:", instructions)
        self.assertIn("9,fast,0.32,0.45,250", instructions)
        self.assertIs(
            fake.request["config"].response_schema, engineer.RaceEngineerAnswer
        )

        # F1 25 race context uses reserve target and lap trend instead of clipping corners.
        ers_25 = compute_ers_advice_f1_25(
            store_percent=62.0,
            deploy_mode="medium",
            harvested_mguk_mj=1.4,
            harvested_mguh_mj=1.0,
            deployed_mj=1.6,
            net_last_lap_percent=2.0,
            current_lap=10,
            total_laps=20,
            track=silverstone,
            hit_ceiling_last_lap=True,
        )
        race_25 = race_state.model_copy(update={"ers": ers_25})
        fake_25 = FakeGemini({"reply": "Use Overtake on exits to avoid the 100% cap."})
        baseline_25 = main.calculate_baseline(
            main.BaselineRequest(
                version="f1_25",
                track_id="silverstone",
                mode="race",
                weather="dry",
            )
        )
        reply_25 = engineer.ask_engineer(
            [engineer.ChatMessage(role="driver", text="How is my battery?")],
            silverstone,
            baseline_25,
            baseline_25.sliders,
            None,
            None,
            client=fake_25,
            race_state=race_25,
        )
        self.assertEqual(reply_25.changes, [])
        prompt_25 = fake_25.request["config"].system_instruction
        self.assertIn('"target_reserve_pct": 45.0', prompt_25)
        self.assertIn('"hit_ceiling_last_lap": true', prompt_25)
        self.assertNotIn("clipping_corners", prompt_25)

    def test_phase_highlights_surface_exit_oversteer_and_wheel_spin(self):
        rows = [
            {
                "turn": "1",
                "apex_speed_kmh": 80,
                "balance_entry": 3.5,
                "balance_exit": 0.1,
                "wheel_spin_percent": 75,
                "braking_while_turning_percent": 13,
            },
            {
                "turn": "8",
                "apex_speed_kmh": 175,
                "balance_entry": 5.7,
                "balance_exit": 2.2,
                "wheel_spin_percent": 0,
                "braking_while_turning_percent": 39,
            },
        ]
        highlights = engineer.summarize_phase_highlights(rows, "f1_26")
        self.assertTrue(
            any(
                "T8" in item and "understeer" in item
                for item in highlights["worst_entry"]
            )
        )
        self.assertTrue(
            any(
                "T1" in item and "oversteer" in item
                for item in highlights["worst_exit"]
            )
        )
        self.assertIn("T1: 75%", highlights["high_wheel_spin"])

    def test_exact_target_value_is_snapped_and_falls_back_when_wrong_direction(self):
        fake = FakeGemini(
            {
                "reply": "Drop front ARB to 12 and rear wing to 41.",
                "changes": [
                    {
                        "slider": "front_arb",
                        "direction": "lower",
                        "size": "small",
                        "target_value": 12.2,
                        "reason": "keep front ARB below rear ARB",
                    },
                    {
                        "slider": "rear_wing",
                        "direction": "lower",
                        "size": "medium",
                        "target_value": 50,  # wrong direction -> falls back to move_slider
                        "reason": "balance high-speed aero",
                    },
                ],
            }
        )
        self.setup_values |= {"front_arb": 18, "rear_wing": 46}
        answer = self.ask(fake, "Understeer in medium corners").json()
        by_slider = {item["slider"]: item for item in answer["changes"]}
        self.assertEqual(by_slider["front_arb"]["value"], 12.0)
        self.assertEqual(by_slider["front_arb"]["size"], "large")
        self.assertEqual(
            by_slider["rear_wing"]["value"],
            move_slider("rear_wing", 46, -1, "medium"),
        )

    def test_deep_mode_uses_deep_model_first_and_falls_back_to_flash(self):
        engineer.rate_limited_models.clear()
        seen_models: list[str] = []

        def generate_content(model, **kwargs):
            seen_models.append(model)
            if model == engineer.DEFAULT_DEEP_MODEL:
                raise errors.APIError(
                    429,
                    {
                        "error": {
                            "message": "Quota exceeded",
                            "status": "RESOURCE_EXHAUSTED",
                        }
                    },
                )
            return SimpleNamespace(text='{"reply": "Deep fallback ok.", "changes": []}')

        fake = SimpleNamespace(
            models=SimpleNamespace(generate_content=generate_content)
        )
        with patch.object(engineer, "create_client", return_value=fake):
            answer = self.client.post(
                "/api/engineer",
                json={
                    **CONDITIONS,
                    "setup": self.setup_values,
                    "messages": [{"role": "driver", "text": "Review my stint"}],
                    "depth": "deep",
                },
            )
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(
            seen_models,
            [engineer.DEFAULT_DEEP_MODEL, engineer.DEFAULT_MODEL],
        )
        engineer.rate_limited_models.clear()

    def test_agent_context_and_suggestions_endpoints(self):
        main.agent_suggestions = None
        ctx = self.client.get("/api/agent/context")
        self.assertEqual(ctx.status_code, 200)
        body = ctx.json()
        self.assertIn("current_setup", body)
        self.assertIn("reference_setups", body)
        self.assertIsNone(body["active_suggestions"])

        pushed = self.client.post(
            "/api/agent/suggestions",
            json={
                "version": "f1_26",
                "track_id": "bahrain",
                "note": "Round 1",
                "changes": [
                    {"slider": "front_arb", "value": 12.4, "reason": "front bite"},
                    {
                        "slider": "front_camber",
                        "value": -4.0,
                        "reason": "clamped to -3.5",
                    },
                    {"slider": "front_arb", "value": 10.0, "reason": "deduplicated"},
                ],
            },
        )
        self.assertEqual(pushed.status_code, 200)
        state = pushed.json()
        self.assertGreaterEqual(state["suggestion_id"], 1)
        by_slider = {item["slider"]: item["value"] for item in state["changes"]}
        self.assertEqual(by_slider, {"front_arb": 10.0, "front_camber": -3.5})

        cleared = self.client.delete("/api/agent/suggestions")
        self.assertEqual(cleared.status_code, 200)
        self.assertIsNone(
            self.client.get("/api/agent/context").json()["active_suggestions"]
        )


if __name__ == "__main__":
    unittest.main()
