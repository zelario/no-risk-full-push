"""The files in data/: every row loads, and they agree with each other."""

import re
import unittest
from pathlib import Path

from src.data_loader import load_segments, load_setups, load_tracks, load_turns
from src.lap_analysis import NEUTRAL_BALANCE_DEGREES
from src.models import TRACK_ATTRIBUTES

LENGTH_TOLERANCE_METRES = 10  # the segments are rounded to 5 m


class DataTest(unittest.TestCase):
    def setUp(self):
        self.tracks = load_tracks()

    def test_track_attributes_and_references_are_valid(self):
        official = {track_id for track_id, track in self.tracks.items() if not track.is_mod}
        for track in self.tracks.values():
            with self.subTest(track=track.track_id):
                self.assertEqual(set(track.attributes), set(TRACK_ATTRIBUTES))
                self.assertTrue(all(0 <= value <= 10 for value in track.attributes.values()))
                self.assertLessEqual(set(track.reference_tracks), official)

    def test_setups_are_inside_the_limits_and_from_the_right_game(self):
        for version in ("f1_25", "f1_26"):
            setups = load_setups(version)  # a slider outside the limits does not load
            self.assertEqual(len({setup.setup_id for setup in setups}), len(setups))
            for setup in setups:
                with self.subTest(version=version, setup=setup.setup_id):
                    self.assertIn(setup.track_id, self.tracks)
                    self.assertIn(f"/{version.replace('_', '-')}/", setup.source_url)
                    minutes, seconds = setup.lap_time_display.split(":")
                    self.assertAlmostEqual(int(minutes) * 60 + float(seconds), setup.lap_time_sec, places=3)

    def test_turns_and_segments_cover_the_whole_lap(self):
        turns, segments = load_turns(), load_segments()
        self.assertEqual(set(turns), set(segments))
        for track_id, track_turns in turns.items():
            with self.subTest(track=track_id):
                length = self.tracks[track_id].length_km * 1000
                numbers = [turn.turn for turn in track_turns]
                distances = [turn.distance_m for turn in track_turns]
                places = ["start", *numbers, "finish"]
                self.assertEqual(len(set(numbers)), len(numbers))
                self.assertEqual(distances, sorted(set(distances)))
                self.assertEqual([part.segment for part in segments[track_id]],
                                 [f"{start}-{end}" for start, end in zip(places, places[1:])])
                self.assertEqual([part.start_m for part in segments[track_id]], [0, *distances])
                self.assertAlmostEqual(sum(part.length_m for part in segments[track_id]), length,
                                       delta=LENGTH_TOLERANCE_METRES)


    def test_neutral_balance_offsets_match_frontend(self):
        setup_ts = (Path(__file__).resolve().parent.parent / "frontend" / "src" / "setup.ts").read_text(encoding="utf-8")
        for version, values in NEUTRAL_BALANCE_DEGREES.items():
            match = re.search(rf"{version}:\s*\[([0-9.,\s]+)\]", setup_ts)
            self.assertIsNotNone(match, f"Missing {version} in setup.ts")
            parsed = tuple(float(item.strip()) for item in match.group(1).split(","))
            self.assertEqual(parsed, values)


if __name__ == "__main__":
    unittest.main()
