"""Tracks added with "Other", always with a fake Gemini client."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import data_loader, engineer, main
from src.models import TRACK_ATTRIBUTES
from src.tests.helpers import CONDITIONS, ApiTestCase, FakeGemini


class AddedTracksTest(ApiTestCase):
    def add_track(self, answer):
        with patch.object(engineer, "create_client", return_value=FakeGemini(answer)):
            return self.client.post("/api/tracks/other", json={"messages": [{"role": "driver", "text": "Kyalami"}]})

    def test_other_track_gets_a_setup_from_its_references(self):
        estimate = {"name": "Kyalami", "country": "South Africa", "length_km": 4.5, "corners": 16,
                    "attributes": dict.fromkeys(TRACK_ATTRIBUTES, 12), "description": "Flowing.",
                    "reference_tracks": ["austria", "made_up", "malaysia_sepang", "hungary"]}
        with (tempfile.TemporaryDirectory() as folder, patch.dict(main.tracks),
              patch.object(data_loader, "MY_TRACKS_FILE", Path(folder) / "my_tracks.json")):
            answer = self.add_track({"reply": "Added.", "track": estimate}).json()
            self.assertEqual(answer, {"reply": "Added.", "track_id": "my_kyalami"})
            saved = data_loader.load_my_tracks()["my_kyalami"]
            self.assertEqual((saved.reference_tracks, set(saved.attributes.values())), (["austria", "hungary"], {10}))
            baseline = self.client.post("/api/interpolate", json={**CONDITIONS, "track_id": "my_kyalami"}).json()
            self.assertEqual({donor["track_id"] for donor in baseline["donor_tracks"]}, {"austria", "hungary"})

    def test_other_track_can_already_exist_or_need_a_question(self):
        self.assertEqual(self.add_track({"reply": "Here.", "existing_track_id": "spa"}).json()["track_id"], "spa")
        self.assertIsNone(self.add_track({"reply": "Which one?"}).json()["track_id"])
        self.assertEqual(self.add_track({"wrong": 1}).status_code, 503)


if __name__ == "__main__":
    unittest.main()
