"""The server: tracks, setups, live connection and who can use it."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from starlette.websockets import WebSocketDisconnect

from src.tests.helpers import CONDITIONS, ApiTestCase


class ServerTest(ApiTestCase):
    def test_tracks_include_mods_and_outlines(self):
        tracks = self.client.get("/api/tracks").json()
        provided = [track for track in tracks if not track["is_custom"]]
        self.assertEqual(len(provided), 33)
        self.assertEqual({len(track["outline"]) for track in provided}, {240})

    def test_my_setups_can_be_saved_listed_and_deleted(self):
        from src import data_loader

        sliders = self.client.post("/api/interpolate", json=CONDITIONS).json()[
            "sliders"
        ]
        with tempfile.TemporaryDirectory() as folder, patch.object(
            data_loader, "MY_SETUPS_FILE", Path(folder) / "my_setups.json"
        ):
            created = self.client.post(
                "/api/my-setups",
                json={
                    "name": "My Silverstone",
                    "version": CONDITIONS["version"],
                    "track_id": CONDITIONS["track_id"],
                    "sliders": sliders,
                },
            )
            blank = self.client.post(
                "/api/my-setups",
                json={
                    "name": "   ",
                    "version": CONDITIONS["version"],
                    "track_id": CONDITIONS["track_id"],
                    "sliders": sliders,
                },
            )
            self.assertEqual(blank.status_code, 422)
            self.assertEqual(created.status_code, 200)
            setup_id = created.json()["setup_id"]
            listed = self.client.get(
                "/api/my-setups",
                params={
                    "version": CONDITIONS["version"],
                    "track_id": CONDITIONS["track_id"],
                },
            ).json()
            self.assertEqual([item["name"] for item in listed], ["My Silverstone"])
            self.assertEqual(
                self.client.delete(f"/api/my-setups/{setup_id}").status_code, 200
            )
            self.assertEqual(
                self.client.get(
                    "/api/my-setups",
                    params={
                        "version": CONDITIONS["version"],
                        "track_id": CONDITIONS["track_id"],
                    },
                ).json(),
                [],
            )

    def test_track_outlines_are_cached(self):
        from src.data_loader import load_track_outlines

        load_track_outlines.cache_clear()
        self.client.get("/api/tracks")
        self.client.get("/api/tracks")
        self.assertEqual(load_track_outlines.cache_info().hits, 1)

    def test_corners_are_numbered_in_order(self):
        tracks = self.client.get("/api/tracks").json()
        corners = {
            track["track_id"]: track["corners"]
            for track in tracks
            if not track["is_custom"]
        }
        self.assertEqual(
            [track_id for track_id, found in corners.items() if not found], ["madrid"]
        )
        self.assertEqual(
            [corner["number"] for corner in corners["malaysia_sepang"]],
            [str(n) for n in range(1, 16)],
        )
        for found in corners.values():
            places = [corner["outline_index"] for corner in found]
            self.assertEqual(places, sorted(places))
            self.assertEqual(len({corner["number"] for corner in found}), len(found))

    def test_setups_are_sorted_by_lap_time(self):
        setups = self.client.get(
            "/api/setups",
            params={
                "version": "f1_25",
                "track_id": "china",
                "mode": "race",
                "weather": "dry",
            },
        ).json()
        times = [setup["lap_time_sec"] for setup in setups]
        self.assertEqual(times, sorted(times))
        self.assertEqual(len(times), 4)

    def test_wrong_requests_are_rejected(self):
        self.assertEqual(
            self.client.post(
                "/api/interpolate", json={**CONDITIONS, "track_id": "x"}
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                "/api/interpolate", json={**CONDITIONS, "version": "f1_24"}
            ).status_code,
            422,
        )

    def test_laps_that_do_not_exist_have_no_replay(self):
        self.assertEqual(self.client.get("/api/session/laps/1/trace").status_code, 404)

    def test_telemetry_stream_sends_the_state(self):
        for headers in ({}, {"origin": "http://localhost:8000"}):
            with self.client.websocket_connect(
                "ws://localhost/ws/telemetry", headers=headers
            ) as socket:
                self.assertFalse(socket.receive_json()["receiving"])

    def test_other_web_pages_cannot_use_the_app(self):
        self.assertEqual(
            self.client.get("/api/status", headers={"host": "example.com"}).status_code,
            400,
        )
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect(
                "ws://localhost/ws/telemetry", headers={"origin": "https://example.com"}
            ):
                pass


if __name__ == "__main__":
    unittest.main()
