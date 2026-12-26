import unittest

from src.data_loader import load_tracks
from src.ers_f1_25 import classify_track_energy_f1_25, compute_ers_advice_f1_25
from src.ers_f1_26 import classify_track_energy_f1_26, compute_ers_advice_f1_26
from src.race_analysis import (
    WeatherStep,
    compute_race_turn_metrics,
    summarize_weather_forecast,
)


class RaceAnalysisTest(unittest.TestCase):
    def test_track_energy_profiles_differ_between_f1_25_and_f1_26(self):
        tracks = load_tracks()
        # Monza has long straights + heavy chicanes: MGU-H makes it energy-rich in F1 25,
        # while losing MGU-H drops it to balanced in F1 26.
        self.assertEqual(classify_track_energy_f1_25(tracks["monza"]), "energy_rich")
        self.assertEqual(classify_track_energy_f1_26(tracks["monza"]), "balanced")

        # Spa drops from balanced (F1 25) to energy-starved (F1 26) without MGU-H.
        self.assertEqual(classify_track_energy_f1_25(tracks["spa"]), "balanced")
        self.assertEqual(classify_track_energy_f1_26(tracks["spa"]), "energy_starved")

        # Bahrain is energy-rich in both; Silverstone and Jeddah are energy-starved in both.
        self.assertEqual(classify_track_energy_f1_25(tracks["bahrain"]), "energy_rich")
        self.assertEqual(classify_track_energy_f1_26(tracks["bahrain"]), "energy_rich")
        self.assertEqual(
            classify_track_energy_f1_25(tracks["silverstone"]), "energy_starved"
        )
        self.assertEqual(
            classify_track_energy_f1_26(tracks["silverstone"]), "energy_starved"
        )
        self.assertEqual(
            classify_track_energy_f1_26(tracks["saudi_arabia"]), "energy_starved"
        )

    def test_f1_25_ers_uses_track_reserve_ceiling_waste_and_attack_window(self):
        tracks = load_tracks()
        silverstone = tracks["silverstone"]  # energy-starved (45% reserve)
        bahrain = tracks["bahrain"]  # energy-rich (25% reserve)

        # Same 38% battery: below reserve on Silverstone (save), healthy on Bahrain (balanced).
        low_silverstone = compute_ers_advice_f1_25(
            store_percent=38.0,
            deploy_mode="medium",
            harvested_mguk_mj=0.8,
            harvested_mguh_mj=1.1,
            deployed_mj=1.5,
            net_last_lap_percent=-3.0,
            current_lap=8,
            total_laps=20,
            track=silverstone,
        )
        self.assertEqual(low_silverstone.action, "save")
        self.assertEqual(low_silverstone.target_reserve_percent, 45.0)
        self.assertEqual(low_silverstone.track_profile, "energy_starved")

        healthy_bahrain = compute_ers_advice_f1_25(
            store_percent=38.0,
            deploy_mode="medium",
            harvested_mguk_mj=1.4,
            harvested_mguh_mj=0.9,
            deployed_mj=1.6,
            net_last_lap_percent=1.0,
            current_lap=8,
            total_laps=20,
            track=bahrain,
        )
        self.assertEqual(healthy_bahrain.action, "balanced")
        self.assertEqual(healthy_bahrain.target_reserve_percent, 25.0)

        # Hitting 100% under braking triggers push to stop wasting harvest.
        ceiling_waste = compute_ers_advice_f1_25(
            store_percent=70.0,
            deploy_mode="medium",
            harvested_mguk_mj=1.6,
            harvested_mguh_mj=1.0,
            deployed_mj=1.2,
            net_last_lap_percent=5.0,
            current_lap=8,
            total_laps=20,
            track=bahrain,
            hit_ceiling_last_lap=True,
        )
        self.assertEqual(ceiling_waste.action, "push")
        self.assertTrue(ceiling_waste.hit_ceiling_last_lap)

        # Within 1.0s of car ahead above reserve recommends attacking with Overtake.
        attack = compute_ers_advice_f1_25(
            store_percent=55.0,
            deploy_mode="medium",
            harvested_mguk_mj=1.2,
            harvested_mguh_mj=0.8,
            deployed_mj=1.5,
            net_last_lap_percent=0.0,
            current_lap=10,
            total_laps=20,
            track=silverstone,
            delta_to_car_ahead_s=0.75,
        )
        self.assertEqual(attack.action, "push")
        self.assertTrue(attack.in_attack_window)

        # Closing laps drain reserve down and push.
        closing = compute_ers_advice_f1_25(
            store_percent=35.0,
            deploy_mode="medium",
            harvested_mguk_mj=1.0,
            harvested_mguh_mj=0.6,
            deployed_mj=1.4,
            net_last_lap_percent=-5.0,
            current_lap=18,
            total_laps=20,
            track=silverstone,
        )
        self.assertEqual(closing.action, "push")

    def test_f1_26_ers_avoids_mid_lap_false_save_and_uses_real_clipping(self):
        tracks = load_tracks()
        silverstone = tracks["silverstone"]  # energy-starved
        bahrain = tracks["bahrain"]  # energy-rich

        # Mid-lap low battery (12%) with low partial harvest (2.0 / 8.5 MJ) on lap 1
        # must NOT falsely scream Save when not actively clipping.
        mid_lap = compute_ers_advice_f1_26(
            store_percent=12.0,
            deploy_mode="medium",
            harvested_mj=2.0,
            deployed_mj=3.2,
            current_lap=1,
            total_laps=20,
            track=bahrain,
            harvest_limit_mj=8.5,
            harvested_last_lap_mj=None,
            min_store_last_lap_percent=None,
            clipping_distance_last_lap_m=0,
            clipping_now=False,
        )
        self.assertEqual(mid_lap.action, "balanced")
        self.assertFalse(mid_lap.clipping_risk)

        # Real straight-line clipping last lap (80m): triggers Save on energy-starved
        # Silverstone (>= 60m), but stays Balanced on energy-rich Bahrain (< 120m).
        clipped_starved = compute_ers_advice_f1_26(
            store_percent=42.0,
            deploy_mode="boost",
            harvested_mj=3.0,
            deployed_mj=3.1,
            current_lap=8,
            total_laps=20,
            track=silverstone,
            harvest_limit_mj=8.0,
            harvested_last_lap_mj=7.2,
            deployed_last_lap_mj=7.5,
            min_store_last_lap_percent=2.0,
            net_last_lap_percent=-3.0,
            clipping_distance_last_lap_m=80,
        )
        self.assertEqual(clipped_starved.action, "save")
        self.assertTrue(clipped_starved.clipping_risk)

        minor_clip_rich = compute_ers_advice_f1_26(
            store_percent=42.0,
            deploy_mode="medium",
            harvested_mj=3.0,
            deployed_mj=3.1,
            current_lap=8,
            total_laps=20,
            track=bahrain,
            harvest_limit_mj=8.5,
            harvested_last_lap_mj=7.8,
            deployed_last_lap_mj=7.7,
            min_store_last_lap_percent=8.0,
            net_last_lap_percent=1.0,
            clipping_distance_last_lap_m=80,
        )
        self.assertEqual(minor_clip_rich.action, "balanced")
        self.assertFalse(minor_clip_rich.clipping_risk)

        # Active clipping right now immediately recommends Save.
        live_clip = compute_ers_advice_f1_26(
            store_percent=1.0,
            deploy_mode="boost",
            harvested_mj=4.0,
            deployed_mj=5.0,
            current_lap=8,
            total_laps=20,
            track=bahrain,
            clipping_now=True,
        )
        self.assertEqual(live_clip.action, "save")
        self.assertTrue(live_clip.clipping_now)
        self.assertTrue(live_clip.clipping_risk)

        # Overtake Mode window (< 1.0s) with sufficient store recommends Push.
        overtake = compute_ers_advice_f1_26(
            store_percent=45.0,
            deploy_mode="medium",
            harvested_mj=4.0,
            deployed_mj=3.8,
            current_lap=8,
            total_laps=20,
            track=silverstone,
            min_store_last_lap_percent=18.0,
            delta_to_car_ahead_s=0.65,
        )
        self.assertEqual(overtake.action, "push")
        self.assertTrue(overtake.in_attack_window)

        # Unused headroom on completed lap recommends Push.
        headroom = compute_ers_advice_f1_26(
            store_percent=65.0,
            deploy_mode="medium",
            harvested_mj=6.5,
            deployed_mj=6.2,
            current_lap=8,
            total_laps=20,
            track=silverstone,
            harvest_limit_mj=8.0,
            harvested_last_lap_mj=7.5,
            deployed_last_lap_mj=7.3,
            min_store_last_lap_percent=42.0,
            net_last_lap_percent=2.0,
        )
        self.assertEqual(headroom.action, "push")
        self.assertFalse(headroom.clipping_risk)

    def test_compute_race_turn_metrics_measures_pace_loss_and_wear_delta(self):
        lap1 = [
            {
                "turn": "1",
                "time_through_s": 5.0,
                "tyre_wear_delta": 0.4,
                "apex_speed_kmh": 110,
            },
            {
                "turn": "2",
                "time_through_s": 3.0,
                "tyre_wear_delta": 0.1,
                "apex_speed_kmh": 210,
            },
        ]
        lap2 = [
            {
                "turn": "1",
                "time_through_s": 5.4,
                "tyre_wear_delta": 0.6,
                "apex_speed_kmh": 106,
            },
            {
                "turn": "2",
                "time_through_s": 3.1,
                "tyre_wear_delta": 0.2,
                "apex_speed_kmh": 208,
            },
        ]
        metrics = compute_race_turn_metrics([lap1, lap2])
        self.assertEqual(len(metrics), 2)
        self.assertAlmostEqual(metrics[0].time_loss_s, 0.2, places=3)
        self.assertAlmostEqual(metrics[0].wear_delta_percent, 0.5, places=3)
        self.assertAlmostEqual(metrics[1].time_loss_s, 0.05, places=3)

        # Single clean lap leaves pace loss as None while still reporting tyre wear.
        single = compute_race_turn_metrics([lap1])
        self.assertIsNone(single[0].time_loss_s)
        self.assertAlmostEqual(single[0].wear_delta_percent, 0.4, places=3)

    def test_summarize_weather_forecast_deduplicates_and_sorts(self):
        steps = [
            WeatherStep(time_offset_min=15, weather="light_rain", rain_percent=65),
            WeatherStep(time_offset_min=5, weather="overcast", rain_percent=20),
            WeatherStep(time_offset_min=15, weather="light_rain", rain_percent=70),
        ]
        summary = summarize_weather_forecast(steps)
        self.assertEqual([step.time_offset_min for step in summary], [5, 15])
        self.assertEqual(summary[1].rain_percent, 65)


if __name__ == "__main__":
    unittest.main()
