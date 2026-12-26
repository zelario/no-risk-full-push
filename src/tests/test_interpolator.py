import unittest

from src.data_loader import load_setups, load_tracks
from src.interpolator import choose_best_setup, compute_weighted_baseline, find_similar_tracks, weigh_setups
from src.models import SLIDERS, snap_slider


class SimilarTracksTest(unittest.TestCase):
    def setUp(self):
        self.tracks = load_tracks()
        self.official = {track_id for track_id, track in self.tracks.items() if not track.is_mod}

    def test_sepang_is_closest_to_shanghai(self):
        similar = find_similar_tracks("malaysia_sepang", self.official, self.tracks)
        self.assertEqual(similar[0].track_id, "china")

    def test_result_is_sorted_and_excludes_the_target(self):
        similar = find_similar_tracks("spa", self.official, self.tracks, top_k=30)
        scores = [track.similarity for track in similar]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertNotIn("spa", [track.track_id for track in similar])

    def test_ties_are_settled_by_track_id(self):
        for copy_id in ("twin_b", "twin_a"):
            self.tracks[copy_id] = self.tracks["china"].model_copy(update={"track_id": copy_id})
        similar = find_similar_tracks("malaysia_sepang", {"twin_b", "twin_a"}, self.tracks)
        self.assertEqual([track.track_id for track in similar], ["twin_a", "twin_b"])


class WeightingTest(unittest.TestCase):
    def test_faster_setups_weigh_more(self):
        setups = [setup for setup in load_setups("f1_25") if setup.track_id == "china" and setup.mode == "tt"]
        weights = weigh_setups(setups)
        self.assertAlmostEqual(sum(weights), 1)
        self.assertEqual(weights, sorted(weights, reverse=True))

    def test_missing_lap_time_gives_equal_weights(self):
        setups = load_setups("f1_25")[:4]
        setups[0] = setups[0].model_copy(update={"lap_time_sec": None})
        self.assertEqual(weigh_setups(setups), [0.25] * 4)

    def test_choose_best_setup_returns_highest_weighted_real_setup(self):
        setups = load_setups("f1_25")[:3]
        self.assertEqual(choose_best_setup(setups, [0.2, 0.5, 0.3]).setup_id, setups[1].setup_id)

    def test_snapping_uses_the_game_steps_and_limits(self):
        self.assertEqual(snap_slider("diff_on_throttle", 83), 85)
        self.assertEqual(snap_slider("front_camber", -3.47), -3.5)
        self.assertEqual(snap_slider("rear_ride_height", 12), 40)


class BaselineTest(unittest.TestCase):
    def test_every_track_and_condition_gives_a_valid_setup(self):
        for version in ("f1_25", "f1_26"):
            all_setups = {setup.setup_id: setup for setup in load_setups(version)}
            for track_id in load_tracks():
                for mode, weather in (("tt", "dry"), ("race", "dry"), ("race", "wet"), ("tt", "wet")):
                    with self.subTest(version=version, track=track_id, mode=mode, weather=weather):
                        baseline = compute_weighted_baseline(load_tracks(), track_id, version, mode, weather)
                        for slider in SLIDERS:
                            value = getattr(baseline.sliders, slider)
                            self.assertEqual(value, snap_slider(slider, value))
                        self.assertLessEqual(set(baseline.donor_setup_ids), set(all_setups))
                        # Base setup must equal one complete real source setup, never a mix.
                        matches_real = any(
                            all(getattr(baseline.sliders, s) == snap_slider(s, getattr(all_setups[sid], s))
                                for s in SLIDERS)
                            for sid in baseline.donor_setup_ids
                        )
                        self.assertTrue(matches_real)

    def test_versions_share_no_setups(self):
        ids = [{setup.setup_id for setup in load_setups(version)} for version in ("f1_25", "f1_26")]
        self.assertFalse(ids[0] & ids[1])

    def test_official_track_uses_only_its_own_setups(self):
        baseline = compute_weighted_baseline(load_tracks(), "monza", "f1_25", "race", "dry")
        self.assertEqual([track.track_id for track in baseline.donor_tracks], ["monza"])

    def test_mod_track_uses_its_reference_tracks(self):
        for track in load_tracks().values():
            if track.is_mod:
                with self.subTest(track=track.track_id):
                    baseline = compute_weighted_baseline(load_tracks(), track.track_id, "f1_26", "race", "dry")
                    self.assertEqual({donor.track_id for donor in baseline.donor_tracks}, set(track.reference_tracks))

    def test_missing_mode_adds_a_notice(self):
        baseline = compute_weighted_baseline(load_tracks(), "monza", "f1_25", "tt", "wet")
        self.assertIn("other_modes", baseline.notices)

    def test_unknown_track_or_version_is_rejected(self):
        with self.assertRaises(ValueError):
            compute_weighted_baseline(load_tracks(), "nowhere", "f1_25", "race", "dry")
        with self.assertRaises(ValueError):
            load_setups("f1_24")


if __name__ == "__main__":
    unittest.main()
