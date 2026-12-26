import asyncio
import math
import socket
import struct
import unittest

from src.data_loader import load_tracks
from src.telemetry import (
    CAR_DAMAGE_SIZE,
    CAR_SETUP,
    CAR_TELEMETRY_SIZE,
    CAR_TELEMETRY_START,
    HEADER,
    LAP_DATA,
    MOTION_EX,
    SESSION_START,
    TelemetryReader,
    identify_track,
    start_listening,
)

CARS = {2025: 22, 2026: 24}
PLAYER = 3


def make_packet(
    packet_format: int, packet_id: int, body: bytes, session_uid: int = 1
) -> bytes:
    return (
        HEADER.pack(
            packet_format, 25, 1, 0, 1, packet_id, session_uid, 0.0, 0, 0, PLAYER, 255
        )
        + body
    )


def for_player(packet_format: int, car: bytes, size: int) -> bytes:
    cars = [bytes(size)] * CARS[packet_format]
    cars[PLAYER] = car.ljust(size, b"\0")
    return b"".join(cars)


def session(
    packet_format=2026,
    weather=0,
    length=5451,
    session_type=15,
    track=2,
    formula=13,
    uid=1,
) -> bytes:
    return make_packet(
        packet_format,
        1,
        SESSION_START.pack(weather, 30, 25, 5, length, session_type, track, formula),
        uid,
    )


def lap(
    number: int, distance: float, last_ms: int = 0, packet_format: int = 2026
) -> bytes:
    values = (
        [last_ms, round(max(distance, 0) * 20)]
        + [0] * 8
        + [distance, 0.0, 0.0]
        + [1, number]
        + [0] * 10
        + [1, 2]
        + [0] * 6
    )
    values = values[:33]
    return make_packet(
        packet_format,
        2,
        for_player(packet_format, LAP_DATA.pack(*values), LAP_DATA.size) + b"\0\0",
    )


def setup(packet_format=2026, front_wing=31) -> bytes:
    car = CAR_SETUP.pack(
        front_wing,
        25,
        80,
        45,
        -3.5,
        -2.0,
        0.0,
        0.1,
        41,
        8,
        5,
        9,
        22,
        47,
        98,
        55,
        50,
        22.0,
        22.1,
        28.5,
        28.6,
        0,
        10.0,
    )
    return make_packet(
        packet_format, 5, for_player(packet_format, car, CAR_SETUP.size) + bytes(4)
    )


def car_telemetry(
    speed: int, throttle: float, steer: float, brake: float, packet_format: int = 2026
) -> bytes:
    car = CAR_TELEMETRY_START.pack(
        speed,
        throttle,
        steer,
        brake,
        0,
        4,
        11000,
        0,
        50,
        0,
        *[400] * 4,
        *[90] * 4,
        95,
        96,
        101,
        102
    )
    return make_packet(
        packet_format,
        6,
        for_player(packet_format, car, CAR_TELEMETRY_SIZE[packet_format]) + bytes(3),
    )


def motion(front_degrees: float, rear_degrees: float, rear_ratio: float = 0.0) -> bytes:
    values = [0.0] * 61
    values[16:20] = [rear_ratio, rear_ratio, 0.0, 0.0]
    values[20:24] = [math.radians(rear_degrees)] * 2 + [math.radians(front_degrees)] * 2
    return make_packet(2026, 13, MOTION_EX.pack(*values))


def damage(wear: float) -> bytes:
    return make_packet(
        2026,
        10,
        for_player(
            2026, struct.pack("<4f", wear, wear, 2 * wear, 2 * wear), CAR_DAMAGE_SIZE
        ),
    )


class PacketSizeTest(unittest.TestCase):
    def test_sizes_match_the_specification(self):
        self.assertEqual(HEADER.size, 29)
        self.assertEqual(
            [len(lap(1, 0, packet_format=2025)), len(lap(1, 0))], [1285, 1399]
        )
        self.assertEqual([len(setup(2025)), len(setup())], [1133, 1233])
        self.assertEqual(
            [len(car_telemetry(1, 0, 0, 0, 2025)), len(car_telemetry(1, 0, 0, 0))],
            [1352, 1448],
        )
        self.assertEqual(len(damage(1)), 1133)
        self.assertEqual(len(motion(0, 0)), 273)


class ReaderTest(unittest.TestCase):
    def setUp(self):
        self.reader = TelemetryReader(load_tracks())

    def drive_lap(self, number: int, front: float, rear: float, wear: float):
        for step in range(60):
            self.reader.read_packet(lap(number, step * 90))
            self.reader.read_packet(
                motion(front, rear, rear_ratio=0.2 if step < 15 else 0.0)
            )
            self.reader.read_packet(car_telemetry(100, 1.0, 0.5, 0.0))
        self.reader.read_packet(damage(wear))

    def test_reads_setup_in_both_formats(self):
        for packet_format in (2025, 2026):
            self.reader.read_packet(setup(packet_format))
            sliders = self.reader.setup
            self.assertEqual(
                (sliders.front_wing, sliders.rear_ride_height, sliders.brake_bias),
                (31, 47, 55),
            )
            self.assertEqual(
                (
                    sliders.rl_pressure,
                    sliders.rr_pressure,
                    sliders.fl_pressure,
                    sliders.fr_pressure,
                ),
                (22.0, 22.1, 28.5, 28.6),
            )

    def test_session_gives_version_mode_and_weather(self):
        self.reader.read_packet(session())
        self.assertEqual(
            (
                self.reader.version,
                self.reader.track_id,
                self.reader.mode,
                self.reader.weather,
            ),
            ("f1_26", "china", "race", "dry"),
        )
        self.reader.read_packet(session(2025, weather=4, session_type=18, formula=0))
        self.assertEqual(
            (self.reader.version, self.reader.mode, self.reader.weather),
            ("f1_25", "tt", "wet"),
        )

    def test_mod_track_is_recognised_by_its_length(self):
        tracks = load_tracks()
        self.assertEqual(identify_track(2, 5451, tracks), "china")
        self.assertEqual(identify_track(2, 5543, tracks), "malaysia_sepang")
        self.assertEqual(identify_track(2, 5148, tracks), "germany_nurburgring")
        self.assertEqual(identify_track(2, 5125, tracks), "india_buddh")
        self.assertIsNone(identify_track(-1, 0, tracks))
        self.assertIsNone(
            identify_track(2, 6500, tracks)
        )  # a mod that the app does not know

    def test_unrecognised_mod_uses_ui_selected_mod_for_turns(self):
        self.reader.set_selected_track("germany_nurburgring")
        self.reader.read_packet(
            session(length=5137)
        )  # between Buddh and Nurburgring -> track_id is None
        self.assertIsNone(self.reader.track_id)
        self.assertEqual(self.reader.effective_track_id(), "germany_nurburgring")
        balance = self.drive(1, 0, 2000, front=5)
        self.assertIn("1", balance)
        self.assertEqual(self.reader.get_state(True).track_length, 5137)

    def test_ambiguous_mod_lengths_return_none(self):
        tracks = dict(load_tracks())
        twin = tracks["malaysia_sepang"].model_copy(
            update={"track_id": "similar_mod", "length_km": 5.555}
        )
        tracks["similar_mod"] = twin
        self.assertIsNone(identify_track(2, 5549, tracks))
        far = tracks["malaysia_sepang"].model_copy(
            update={"track_id": "similar_mod", "length_km": 5.588}
        )
        tracks["similar_mod"] = far
        self.assertEqual(identify_track(2, 5543, tracks), "malaysia_sepang")
        official_only = {
            track_id: track for track_id, track in tracks.items() if not track.is_mod
        }
        self.assertIsNone(identify_track(2, 6500, official_only))

    def test_summary_describes_the_last_laps(self):
        self.reader.read_packet(session())
        self.reader.read_packet(damage(0))
        self.drive_lap(1, front=5, rear=3, wear=2)
        self.assertIsNone(self.reader.summary)
        self.reader.read_packet(lap(2, 1, last_ms=95123))
        summary = self.reader.summary
        self.assertEqual(summary.lap_times, [95.123])
        self.assertAlmostEqual(summary.balance_slow, 2, places=1)
        self.assertIsNone(summary.balance_fast)
        self.assertEqual(summary.wheel_spin_percent, 25)
        self.assertEqual(summary.tyre_temperatures, [101, 102, 95, 96])
        self.assertEqual(summary.tyre_wear_per_lap, [4, 4, 2, 2])

    def test_laps_are_measured_turn_by_turn(self):
        self.reader.read_packet(session(length=5543))
        for number in (1, 2):
            for distance in range(0, 5543, 5):
                near_turn_9 = (
                    3040 <= distance <= 3140
                )  # braking for the hairpin of Sepang, then a rear slide
                after_turn_9 = 3140 < distance <= 3190
                self.reader.read_packet(lap(number, distance, last_ms=110860))
                self.reader.read_packet(
                    motion(3, 5 if after_turn_9 else 3, 0.2 if after_turn_9 else 0)
                )
                self.reader.read_packet(
                    car_telemetry(
                        80 if near_turn_9 else 200,
                        0 if near_turn_9 else 1.0,
                        0.5,
                        0.8 if near_turn_9 else 0,
                    )
                )
        self.reader.read_packet(lap(3, 1, last_ms=110860))
        tables = self.reader.measure_laps("malaysia_sepang")
        turns = {row["turn"]: row for row in tables.turns}
        self.assertEqual(len(turns), 15)
        nine = turns["9"]
        self.assertEqual(
            (nine["braking_point_m"], nine["apex_speed_kmh"], nine["exit_speed_kmh"]),
            (100, 80, 200),
        )
        self.assertAlmostEqual(nine["turn_time_s"], 150 / 50, places=2)  # 50 m/s
        self.assertEqual(nine["balance_entry"], 0)
        self.assertLess(nine["balance_exit"], -0.9)
        self.assertGreater(nine["wheel_spin_percent"], 50)
        self.assertEqual(
            (turns["4"]["braking_point_m"], turns["4"]["wheel_spin_percent"]), (None, 0)
        )
        self.assertEqual(
            [tables.segments[0]["segment"], tables.segments[-1]["segment"]],
            ["start-1", "15-finish"],
        )
        self.assertAlmostEqual(
            sum(row["segment_time_s"] for row in tables.segments), 110.8, places=0
        )
        worst = self.reader.session.laps[-1].worst_turns
        self.assertEqual((len(worst), worst[0].turn, worst[0].phase), (3, "9", "exit"))
        self.assertIsNone(self.reader.measure_laps("madrid"))  # no numbered turns

    def drive(self, number, start, end, front):
        """Drive part of a lap and return the exit balance of the turns in the live view."""
        for distance in range(start, end, 5):
            self.reader.read_packet(lap(number, distance, last_ms=95123))
            self.reader.read_packet(motion(front, 3))
            self.reader.read_packet(car_telemetry(150, 1.0, 0.5, 0.0))
        return {row["turn"]: row["balance_exit"] for row in self.reader.live.turns}

    def test_live_view_only_has_the_current_lap(self):
        self.reader.read_packet(session(length=5543))
        balance = self.drive(1, 0, 3300, front=5)
        self.assertEqual(
            (list(balance)[0], list(balance)[-1], self.reader.latest_turn),
            ("1", "9", "9"),
        )
        self.assertIsNone(
            self.reader.summary
        )  # no complete lap yet, so the engineer gets these turns
        self.assertEqual(len(self.reader.measure_laps("malaysia_sepang").turns), 9)
        self.assertEqual(len(self.drive(1, 3300, 5543, front=5)), 15)
        self.reader.read_packet(lap(2, 1, last_ms=95123))
        self.assertEqual(
            (self.reader.live.summary, self.reader.live.turns, self.reader.latest_turn),
            (None, [], None),
        )
        self.assertEqual(self.reader.get_state(True).last_lap, 95.123)
        self.assertLess(len(self.drive(2, 5, 1500, front=4)), 9)

    def test_session_keeps_every_lap_and_its_average(self):
        self.reader.read_packet(session(length=5543))
        self.reader.read_packet(setup())
        self.drive(1, 0, 5543, front=5)
        self.drive(2, 0, 1000, front=5)
        self.reader.read_packet(
            setup(front_wing=35)
        )  # this lap does not count, but the ones before stay
        self.assertEqual(len(self.reader.measure_laps("malaysia_sepang").history), 1)
        self.drive(2, 1000, 5543, front=5)
        self.drive(3, 0, 5543, front=4)
        self.drive(4, 0, 5543, front=3)
        self.reader.read_packet(lap(5, 1, last_ms=94000))
        saved = self.reader.session
        self.assertEqual([row.time for row in saved.laps], [95.123, 95.123, 94.0])
        self.assertEqual(
            [row.turns[0]["balance_exit"] for row in saved.laps], [2, 1, 0]
        )
        self.assertEqual(
            saved.average.turns[0]["balance_exit"], 0.5
        )  # only the laps with the last setup
        self.assertEqual(saved.average.summary.lap_times, [95.123, 94.0])
        self.assertEqual(
            (len(saved.laps[0].trace.time), saved.laps[0].trace.speed[100]), (1109, 150)
        )
        self.assertNotIn("trace", saved.model_dump()["laps"][0])
        tables = self.reader.measure_laps("malaysia_sepang")
        self.assertEqual(tables.comparison[0]["laps"], 2)
        self.assertEqual(len(tables.history), 2)
        self.assertEqual(tables.history[0]["changes_from_previous"], "initial")
        self.assertIn("front_wing 31->35", tables.history[1]["changes_from_previous"])
        self.assertEqual(tables.history[0]["top_speed"], 150)
        self.assertIn("wheel_spin_percent", tables.history[0])
        self.assertEqual(
            (saved.average.summary.balance_medium, len(saved.average.worst_turns)),
            (0.5, 3),
        )
        self.assertAlmostEqual(saved.average.worst_turns[0].deviation, -1.5, places=1)

        self.reader.read_packet(
            session(length=5543, uid=2)
        )  # the driver starts the session again
        self.assertEqual(
            (self.reader.session, self.reader.get_state(True).session_laps), (saved, 3)
        )
        self.reader.read_packet(
            session(length=5543, session_type=18, uid=3)
        )  # another type of session
        self.assertEqual(self.reader.session.laps, [])

    def test_changing_the_setup_or_session_clears_the_summary(self):
        self.reader.read_packet(session())
        self.reader.read_packet(setup())
        self.drive_lap(1, 5, 3, 1)
        self.reader.read_packet(lap(2, 1, last_ms=95123))
        self.assertIsNotNone(self.reader.summary)
        self.reader.read_packet(setup(front_wing=35))
        self.assertIsNone(self.reader.summary)
        self.assertIsNone(self.reader.live.summary)
        self.reader.read_packet(session(uid=2))
        self.assertIsNone(self.reader.setup)

    def test_broken_packets_are_ignored(self):
        for data in (
            b"",
            b"hello",
            session()[:32],
            setup()[:60],
            make_packet(2023, 1, bytes(50)),
            make_packet(2026, 5, b"\xff" * 1300),
        ):
            self.reader.read_packet(data)
        self.assertIsNone(self.reader.setup)

    def test_receives_packets_from_the_network(self):
        async def send_and_read():
            transport = await start_listening(self.reader, 0)
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sound_bridge:
                sound_bridge.sendto(setup(), transport.get_extra_info("sockname"))
                await asyncio.sleep(0.2)
            transport.close()

        asyncio.run(send_and_read())
        self.assertTrue(self.reader.listening)
        self.assertEqual(
            (self.reader.packet_count, self.reader.setup.front_wing), (1, 31)
        )

    def test_says_when_the_port_is_taken(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as other_app:
            other_app.bind(("127.0.0.1", 0))
            self.assertIsNone(
                asyncio.run(start_listening(self.reader, other_app.getsockname()[1]))
            )
        self.assertFalse(self.reader.listening)


if __name__ == "__main__":
    unittest.main()
