"""What is measured on every turn of a lap."""

import unittest

from src.lap_analysis import (
    compare_with_fastest,
    match_braking_zones,
    measure_handling,
    resample_lap,
)
from src.sessions import find_worst_turns


class LapAnalysisTest(unittest.TestCase):
    def test_fastest_pass_is_the_reference_of_the_driver(self):
        def pass_(time, braking_point, entry_speed):
            return [
                {
                    "turn": "1",
                    "time_through_s": time,
                    "braking_point_m": braking_point,
                    "entry_speed_kmh": entry_speed,
                    "apex_speed_kmh": 90,
                    "exit_speed_kmh": 140,
                }
            ]

        self.assertEqual(
            compare_with_fastest([pass_(5.0, 80, 210)]), []
        )  # one lap has nothing to compare with
        (row,) = compare_with_fastest(
            [pass_(5.0, 80, 210), pass_(4.8, 100, 200), pass_(5.2, 60, 220)]
        )
        self.assertEqual(
            (
                row["mean_time_lost_s"],
                row["fastest_braking_point_m"],
                row["mean_braking_point_m"],
            ),
            (0.2, 100, 80),
        )
        self.assertEqual(row["median_braking_point_m"], 80)
        self.assertEqual(
            (
                row["last_time_lost_s"],
                row["last_braking_point_m"],
                row["last_entry_speed_kmh"],
            ),
            (0.4, 60, 220),
        )
        self.assertGreater(row["std_braking_point_m"], 0)
        self.assertGreater(row["std_time_through_s"], 0)

    def test_best_pass_prefers_stronger_exit_over_late_braking_dive(self):
        # Pass A is 0.02 s quicker through the turn but exits 20 km/h slower than Pass B.
        pass_a = [
            {
                "turn": "1",
                "time_through_s": 4.98,
                "braking_point_m": 70,
                "entry_speed_kmh": 220,
                "apex_speed_kmh": 85,
                "exit_speed_kmh": 130,
                "full_throttle_after_m": 40,
            }
        ]
        pass_b = [
            {
                "turn": "1",
                "time_through_s": 5.00,
                "braking_point_m": 90,
                "entry_speed_kmh": 205,
                "apex_speed_kmh": 92,
                "exit_speed_kmh": 150,
                "full_throttle_after_m": 20,
            }
        ]
        (row,) = compare_with_fastest([pass_a, pass_b])
        self.assertEqual(
            (
                row["fastest_braking_point_m"],
                row["fastest_exit_speed_kmh"],
                row["fastest_full_throttle_after_m"],
                row["std_braking_point_m"],
            ),
            (90, 150, 20, None),
        )

    def test_braking_while_turning_is_measured(self):
        def turn(brake_until):
            lap_ = [
                {
                    "time": index / 10,
                    "speed": 150 - 50 * (index == 40),
                    "throttle": 0.0,
                    "gear": 3,
                    "brake": 0.8 * (20 <= index < brake_until),
                    "steer": 0.4 * (30 <= index < 50),
                    "front_slip": 5,
                    "rear_slip": 3,
                    "front_ratio": 0,
                    "rear_ratio": 0,
                }
                for index in range(100)
            ]
            return measure_handling(lap_, [("1", 200)])[0][
                "braking_while_turning_percent"
            ]

        self.assertEqual(turn(30), 0)  # brakes in a straight line
        self.assertGreater(turn(41), 90)  # still braking at the slowest point
        lap_ = [
            {
                "time": index / 10,
                "speed": 150 - 50 * (index == 40),
                "throttle": 0.0,
                "gear": 3,
                "brake": 0.0,
                "steer": 0.6 * (30 <= index < 50),
                "front_slip": 5,
                "rear_slip": 3,
                "front_ratio": 0,
                "rear_ratio": 0,
            }
            for index in range(100)
        ]
        row = measure_handling(lap_, [("1", 200)])[0]
        self.assertAlmostEqual(row["mean_steer_percent"], 60.0)
        self.assertAlmostEqual(row["max_steer_percent"], 60.0)
        self.assertAlmostEqual(row["min_throttle_percent"], 0.0)

    def test_worst_turns_are_the_least_balanced(self):
        rows = [
            ("1", 0.5, None),
            ("2", -1.0, 3.0),
            ("3", None, None),
            ("4", -2.5, 1.0),
            ("5", 0.1, 0.9),
        ]
        worst = find_worst_turns(
            [
                {"turn": turn, "balance_entry": entry, "balance_exit": exit_}
                for turn, entry, exit_ in rows
            ]
        )
        self.assertEqual(
            [(turn.turn, turn.phase, turn.balance) for turn in worst],
            [("2", "exit", 3.0), ("4", "entry", -2.5), ("5", "exit", 0.9)],
        )

    def test_worst_turns_weigh_corner_speed(self):
        rows = [
            {
                "turn": "1",
                "balance_entry": 2.0,
                "balance_exit": None,
                "entry_speed_kmh": 75,
            },
            {
                "turn": "2",
                "balance_entry": 1.6,
                "balance_exit": None,
                "entry_speed_kmh": 240,
            },
        ]
        worst = find_worst_turns(rows)
        self.assertEqual([turn.turn for turn in worst], ["2", "1"])

    def test_resample_lap_interpolates_continuous_fields_and_keeps_discrete_gear(self):
        samples = [
            {
                "distance": 0.0,
                "time": 0.0,
                "speed": 200.0,
                "brake": 0.0,
                "throttle": 1.0,
                "gear": 6,
                "steer": 0.0,
                "front_slip": 1.0,
                "rear_slip": 1.0,
                "front_ratio": 0.0,
                "rear_ratio": 0.0,
            },
            {
                "distance": 10.0,
                "time": 1.0,
                "speed": 100.0,
                "brake": 1.0,
                "throttle": 0.0,
                "gear": 3,
                "steer": 0.4,
                "front_slip": 5.0,
                "rear_slip": 3.0,
                "front_ratio": 0.2,
                "rear_ratio": 0.1,
            },
        ]
        resampled = resample_lap(samples, 10.0)
        mid = resampled[1]
        self.assertAlmostEqual(mid["time"], 0.5)
        self.assertAlmostEqual(mid["speed"], 150.0)
        self.assertAlmostEqual(mid["brake"], 0.5)
        self.assertAlmostEqual(mid["front_slip"], 3.0)
        self.assertIn(mid["gear"], (3, 6))
        self.assertIsInstance(mid["gear"], int)

    def test_braking_belongs_to_the_right_turn(self):
        def lap_braking(start, end):
            return [{"brake": float(start <= index < end)} for index in range(100)]

        # Turns at points 40 and 50: braking for the second one that starts just before the first...
        self.assertEqual(
            match_braking_zones(lap_braking(39, 50), [40, 50]), {1: (39, 50)}
        )
        # ...and braking for a chicane that goes on after its first turn.
        self.assertEqual(
            match_braking_zones(lap_braking(15, 47), [40, 50]), {0: (15, 47)}
        )

        # Heavy braking before turn 0 followed by light trail braking past it still belongs to turn 0.
        trail = [
            {"brake": 1.0 if 30 <= index < 40 else (0.2 if 40 <= index < 52 else 0.0)}
            for index in range(100)
        ]
        self.assertEqual(match_braking_zones(trail, [40, 50]), {0: (30, 52)})

    def test_late_apex_still_measures_exit_balance_and_speed(self):
        # Turn marker at 200 m (index 40), real slowest point 55 m later at 255 m (index 51).
        lap_ = [
            {
                "time": index / 10,
                "speed": 90 + abs(index - 51) * 8,
                "throttle": 0.9 if index > 51 else 0.0,
                "gear": 3,
                "brake": 0.8 if 30 <= index < 46 else 0.0,
                "steer": 0.4 if 42 <= index <= 62 else 0.0,
                "front_slip": 5.0 if index < 51 else 3.0,
                "rear_slip": 2.0 if index < 51 else 4.5,
                "front_ratio": 0.0,
                "rear_ratio": 0.2 if index > 53 else 0.0,
            }
            for index in range(100)
        ]
        row = measure_handling(lap_, [("1", 200)])[0]
        self.assertEqual(row["apex_speed_kmh"], 90)
        self.assertGreater(row["exit_speed_kmh"], row["apex_speed_kmh"])
        self.assertAlmostEqual(row["balance_exit"], -1.5)
        self.assertIsNotNone(row["wheel_spin_percent"])


if __name__ == "__main__":
    unittest.main()
