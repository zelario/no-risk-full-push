"""The race engineer, always with a fake Gemini client."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from google.genai import errors

from src import engineer
from src.models import CHANGE_SIZES, CHANGE_STEPS, SLIDERS, move_slider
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

    def test_falls_back_to_flash_lite_when_primary_hits_rate_limit(self):
        engineer.primary_rate_limited = False
        engineer.quota_exhausted = False
        seen_models: list[str] = []

        def generate_content(model, **kwargs):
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
            return SimpleNamespace(text='{"reply": "Fallback worked.", "changes": []}')

        fake = SimpleNamespace(
            models=SimpleNamespace(generate_content=generate_content)
        )
        answer = self.ask(fake, "Understeer in turn 7").json()
        self.assertEqual(answer["reply"], "Fallback worked.")
        self.assertEqual(seen_models, [engineer.DEFAULT_MODEL, engineer.FALLBACK_MODEL])
        self.assertFalse(engineer.is_quota_exhausted())
        engineer.primary_rate_limited = False

    def test_check_key_falls_back_to_flash_lite_on_primary_rate_limit(self):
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
        self.assertEqual(seen_models, [engineer.DEFAULT_MODEL, engineer.FALLBACK_MODEL])
        self.assertTrue(engineer.primary_rate_limited)
        self.assertFalse(engineer.is_quota_exhausted())
        engineer.primary_rate_limited = False


if __name__ == "__main__":
    unittest.main()
