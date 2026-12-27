import asyncio
import math
import socket
import struct
import unittest

from src.data_loader import load_tracks
from src.telemetry import (
    CAR_DAMAGE_SIZE,
    CAR_SETUP,
    CAR_STATUS_PREFIX,
    CAR_STATUS_TAIL,
    CAR_TELEMETRY_SIZE,
    CAR_TELEMETRY_START,
    HEADER,
    LAP_DATA,
    MOTION_EX,
    SESSION_SAFETY_CAR_OFFSET,
    SESSION_START,
    WEATHER_FORECAST_COUNT_OFFSET,
    WEATHER_FORECAST_SAMPLE,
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
    total_laps=20,
    safety_car=0,
    forecast: list[tuple[int, int, int, int]] | None = None,
) -> bytes:
    start = SESSION_START.pack(
        weather, 30, 25, total_laps, length, session_type, track, formula
    )
    if forecast is None and safety_car == 0:
        return make_packet(packet_format, 1, start, uid)
    body = bytearray(
        WEATHER_FORECAST_COUNT_OFFSET + 1 + 64 * WEATHER_FORECAST_SAMPLE.size
    )
    body[: len(start)] = start
    body[SESSION_SAFETY_CAR_OFFSET] = safety_car
    samples = forecast or []
    body[WEATHER_FORECAST_COUNT_OFFSET] = len(samples)
    offset = WEATHER_FORECAST_COUNT_OFFSET + 1
    for index, (s_type, mins, s_weather, rain_pct) in enumerate(samples):
        WEATHER_FORECAST_SAMPLE.pack_into(
            body,
            offset + index * WEATHER_FORECAST_SAMPLE.size,
            s_type,
            mins,
            s_weather,
            30,
            2,
            24,
            2,
            rain_pct,
        )
    return make_packet(packet_format, 1, bytes(body), uid)


def car_status(
    store_j: float,
    deploy_mode: int = 1,
    harvested_j: float = 800_000.0,
    deployed_j: float = 600_000.0,
    visual_compound: int = 17,
    tyre_age: int = 4,
    packet_format: int = 2025,
    harvested_mguh_j: float = 0.0,
    mguk_power_w: float = 120_000.0,
    harvest_limit_j: float = 8_000_000.0,
) -> bytes:
    stride = 55 if packet_format == 2025 else 59
    prefix = CAR_STATUS_PREFIX.pack(
        0,
        0,
        1,
        56,
        0,
        20.0,
        110.0,
        15.0,
        12500,
        4000,
        8,
        0,
        0,
        visual_compound,
        visual_compound,
        tyre_age,
        0,
        600_000.0,
        mguk_power_w,
        store_j,
        deploy_mode,
        harvested_j,
        harvested_mguh_j,
    )
    if stride == 59:
        extra = struct.pack("<f", harvest_limit_j)
    else:
        extra = bytes(stride - CAR_STATUS_PREFIX.size - CAR_STATUS_TAIL.size)
    tail = CAR_STATUS_TAIL.pack(deployed_j, 0)
    return make_packet(
        packet_format, 7, for_player(packet_format, prefix + extra + tail, stride)
    )


def lap(
    number: int,
    distance: float,
    last_ms: int = 0,
    packet_format: int = 2026,
    delta_front_ms: int = 0,
    car_position: int = 1,
) -> bytes:
    values = (
        [last_ms, round(max(distance, 0) * 20)]
        + [0, 0, 0, 0, delta_front_ms % 60_000, delta_front_ms // 60_000, 0, 0]
        + [distance, 0.0, 0.0]
        + [car_position, number]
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
        102,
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


def event(code: bytes, packet_format: int = 2026) -> bytes:
    return make_packet(packet_format, 3, code.ljust(16, b"\0"))


def participants(
    team_id: int,
    colours: list[tuple[int, int, int]] | None = None,
    packet_format: int = 2025,
) -> bytes:
    car = bytearray(57)
    car[3] = team_id
    rgb_list = colours or []
    car[44] = len(rgb_list)
    for idx, (red, green, blue) in enumerate(rgb_list[:4]):
        car[45 + idx * 3 : 48 + idx * 3] = bytes((red, green, blue))
    return make_packet(
        packet_format, 4, bytes([20]) + for_player(packet_format, bytes(car), 57)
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
        self.assertEqual(
            [
                len(car_status(2_000_000, packet_format=2025)),
                len(car_status(2_000_000, packet_format=2026)),
            ],
            [1239, 1445],
        )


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

    def test_race_state_tracks_ers_weather_tyres_prediction_and_turn_wear(self):
        # Time trial keeps race state None.
        self.reader.read_packet(
            session(packet_format=2025, session_type=18, length=5543, uid=10)
        )
        self.assertIsNone(self.reader.get_state(True).race)

        # Race session with weather forecast and 20 total laps.
        self.reader.read_packet(
            session(
                packet_format=2025,
                session_type=15,
                length=5543,
                total_laps=20,
                uid=1,
                forecast=[
                    (15, 0, 1, 10),
                    (15, 10, 3, 65),
                    (15, 20, 4, 90),
                ],
            )
        )
        self.reader.read_packet(
            car_status(
                store_j=2_800_000.0,
                deploy_mode=2,
                harvested_j=1_000_000.0,
                deployed_j=1_200_000.0,
                visual_compound=17,
                tyre_age=3,
                packet_format=2025,
            )
        )

        # Drive 4 clean laps with gradually increasing wear and lap times.
        lap_times_ms = [92000, 92200, 92400, 92600]
        for lap_num, last_ms in enumerate(lap_times_ms, start=1):
            base_wear = (lap_num - 1) * 5.0
            for distance in range(0, 5543, 50):
                progress_wear = base_wear + (distance / 5543) * 5.0
                self.reader.read_packet(damage(progress_wear / 2))
                self.reader.read_packet(
                    lap(lap_num, distance, last_ms=last_ms, packet_format=2025)
                )
                self.reader.read_packet(motion(4.0, 3.0))
                self.reader.read_packet(
                    car_telemetry(150, 1.0, 0.5, 0.0, packet_format=2025)
                )
            if lap_num == 1:
                self.reader.read_packet(car_status(2_400_000.0, packet_format=2025))
        self.reader.read_packet(lap(5, 10, last_ms=92600, packet_format=2025))

        race = self.reader.get_state(True).race
        self.assertIsNotNone(race)
        self.assertEqual((race.current_lap, race.total_laps), (5, 20))
        self.assertEqual(len(race.rain_forecast), 3)
        self.assertEqual(race.rain_forecast[1].rain_percent, 65)
        self.assertEqual(race.ers.store_percent, 60.0)
        self.assertEqual(race.tyres.compound, "medium")
        self.assertGreater(race.tyres.max_wear_percent, 18.0)
        self.assertEqual(len(race.lap_history), 4)
        self.assertGreater(len(race.turn_metrics), 0)
        self.assertTrue(any((m.wear_delta_percent or 0) > 0 for m in race.turn_metrics))

    def test_car_status_parses_2026_format(self):
        self.reader.read_packet(
            session(packet_format=2026, session_type=15, total_laps=15, uid=1)
        )
        self.reader.read_packet(
            car_status(
                store_j=3_200_000.0,
                deploy_mode=3,
                harvested_j=5_200_000.0,
                deployed_j=4_800_000.0,
                visual_compound=16,
                tyre_age=1,
                packet_format=2026,
            )
        )
        race = self.reader.get_state(True).race
        self.assertEqual(race.ers.version, "f1_26")
        self.assertEqual(race.ers.store_percent, 80.0)
        self.assertEqual(race.ers.deploy_mode, "boost")
        self.assertEqual(race.ers.harvested_mj, 5.2)
        self.assertEqual(race.ers.deployed_mj, 4.8)
        self.assertEqual(race.ers.harvest_limit_mj, 8.0)
        self.assertEqual(race.tyres, None)  # no damage packet yet

    def test_f1_26_tracks_real_clipping_distance_and_overtake_gap(self):
        # Silverstone (track=7, length=5891) in F1 26 race mode
        self.reader.read_packet(
            session(
                packet_format=2026,
                session_type=15,
                track=7,
                length=5891,
                formula=13,
                total_laps=20,
                uid=1,
            )
        )
        # Drive a straight at 240 km/h full throttle while battery drops to 1% (clipping for 150m).
        for step, distance in enumerate(range(100, 350, 25)):
            self.reader.read_packet(
                lap(1, distance, packet_format=2026, delta_front_ms=750, car_position=2)
            )
            store = 2_000_000.0 if step < 3 else 40_000.0  # drops to 1% at step 3
            self.reader.read_packet(
                car_status(
                    store_j=store,
                    deploy_mode=3,
                    harvested_j=6_400_000.0,
                    deployed_j=6_600_000.0,
                    packet_format=2026,
                    mguk_power_w=350_000.0 if step < 3 else 0.0,
                )
            )
            self.reader.read_packet(
                car_telemetry(240, 1.0, 0.0, 0.0, packet_format=2026)
            )

        live_race = self.reader.get_state(True).race
        self.assertEqual(live_race.ers.track_profile, "energy_starved")
        self.assertTrue(live_race.ers.clipping_now)
        self.assertEqual(live_race.ers.action, "save")
        self.assertAlmostEqual(live_race.ers.delta_to_car_ahead_s, 0.75, places=2)
        self.assertTrue(live_race.ers.in_attack_window)

        # Cross finish line into lap 2 with recovered battery: completed-lap clipping distance stays recorded.
        self.reader.read_packet(
            car_status(
                store_j=1_800_000.0,
                deploy_mode=1,
                harvested_j=0.0,  # simulates CarStatus resetting before LapData increments
                deployed_j=0.0,
                packet_format=2026,
            )
        )
        self.reader.read_packet(
            lap(
                2,
                10,
                last_ms=91000,
                packet_format=2026,
                delta_front_ms=1400,
                car_position=2,
            )
        )
        next_race = self.reader.get_state(True).race
        self.assertFalse(next_race.ers.clipping_now)
        self.assertGreaterEqual(next_race.ers.clipping_distance_last_lap_m, 150)
        self.assertEqual(next_race.ers.harvested_last_lap_mj, 6.4)
        self.assertEqual(next_race.ers.deployed_last_lap_mj, 6.6)
        self.assertEqual(next_race.ers.action, "save")
        self.assertFalse(next_race.ers.in_attack_window)
        self.assertGreater(len(next_race.ers.last_lap_trace), 0)
        self.assertTrue(any(point.clipping for point in next_race.ers.last_lap_trace))

    def test_f1_25_tracks_mguk_mguh_split_and_ceiling_waste(self):
        # Bahrain (track=3, length=5412) in F1 25 race mode
        self.reader.read_packet(
            session(
                packet_format=2025,
                session_type=15,
                track=3,
                length=5412,
                formula=0,
                total_laps=20,
                uid=1,
            )
        )
        self.reader.read_packet(lap(1, 500, packet_format=2025))
        self.reader.read_packet(
            car_status(
                store_j=4_000_000.0,  # 100% full
                deploy_mode=1,
                harvested_j=1_400_000.0,
                harvested_mguh_j=900_000.0,
                deployed_j=1_100_000.0,
                packet_format=2025,
            )
        )
        # Braking while at 100% store flags ceiling waste.
        self.reader.read_packet(car_telemetry(180, 0.0, 0.0, 0.9, packet_format=2025))
        # Complete lap 1 at 72% store -> hit_ceiling_last_lap triggers Push.
        self.reader.read_packet(
            car_status(
                store_j=2_880_000.0,
                deploy_mode=1,
                harvested_j=1_500_000.0,
                harvested_mguh_j=1_100_000.0,
                deployed_j=1_400_000.0,
                packet_format=2025,
            )
        )
        self.reader.read_packet(lap(2, 10, last_ms=93000, packet_format=2025))
        race = self.reader.get_state(True).race
        self.assertEqual(race.ers.version, "f1_25")
        self.assertEqual(race.ers.track_profile, "energy_rich")
        self.assertEqual(race.ers.harvested_mguk_mj, 1.5)
        self.assertEqual(race.ers.harvested_mguh_mj, 1.1)
        self.assertTrue(race.ers.hit_ceiling_last_lap)
        self.assertEqual(race.ers.action, "push")
        self.assertEqual(len(race.ers.lap_history), 1)
        self.assertTrue(race.ers.lap_history[0].hit_ceiling)

    def test_practice_and_qualifying_keep_race_state_none_while_sprint_enables_it(self):
        # Practice (1) and Qualifying (5) must keep the TT/Setup view (race=None).
        for non_race_type in (1, 5, 8, 18):
            self.reader.read_packet(
                session(
                    packet_format=2026,
                    session_type=non_race_type,
                    uid=non_race_type + 1,
                )
            )
            self.assertIsNone(self.reader.get_state(True).race)

        # Sprint / Race 2 (16) enables Race Hub.
        self.reader.read_packet(session(packet_format=2026, session_type=16, uid=50))
        self.assertIsNotNone(self.reader.get_state(True).race)

    def test_pit_stop_isolates_new_stint_wear_rate_and_flashback_deduplicates_laps(
        self,
    ):
        self.reader.read_packet(
            session(
                packet_format=2025, session_type=15, length=5543, total_laps=20, uid=1
            )
        )
        # Stint 1: 2 high-wear laps (8%/lap).
        for lap_num in (1, 2):
            start_wear = (lap_num - 1) * 8.0
            for distance in range(0, 5543, 100):
                wear = start_wear + (distance / 5543) * 8.0
                self.reader.read_packet(damage(wear / 2))
                self.reader.read_packet(
                    lap(lap_num, distance, last_ms=92000, packet_format=2025)
                )
                self.reader.read_packet(motion(4.0, 3.0))
                self.reader.read_packet(
                    car_telemetry(150, 1.0, 0.5, 0.0, packet_format=2025)
                )
        self.reader.read_packet(lap(3, 10, last_ms=92000, packet_format=2025))
        stint1 = self.reader.get_state(True).race
        self.assertEqual(len(stint1.lap_history), 2)
        self.assertGreater(stint1.tyres.wear_per_lap_percent, 7.0)

        # Flashback to lap 2: removes old lap 2 entry so re-running lap 2 never duplicates it.
        self.reader.read_packet(lap(2, 500, last_ms=92000, packet_format=2025))
        self.assertEqual(
            [item.lap_number for item in self.reader.get_state(True).race.lap_history],
            [1],
        )
        self.reader.read_packet(lap(3, 10, last_ms=92100, packet_format=2025))
        self.assertEqual(
            [item.lap_number for item in self.reader.get_state(True).race.lap_history],
            [1, 2],
        )

        # Pit stop on lap 3: wear drops from ~16% to 1%, starting stint 2 with no stale wear_rate.
        self.reader.read_packet(damage(0.5))
        self.reader.read_packet(lap(4, 10, last_ms=112000, packet_format=2025))
        stint2 = self.reader.get_state(True).race
        self.assertEqual(stint2.lap_history[-1].stint, 2)
        self.assertIsNone(stint2.tyres.wear_per_lap_percent)

    def test_status_before_session_still_resolves_f1_26_deploy_mode(self):
        # Packet 7 arrives before Packet 1: deploy_mode_code=3 must still resolve to "boost".
        self.reader.read_packet(
            car_status(store_j=2_400_000.0, deploy_mode=3, packet_format=2026)
        )
        self.reader.read_packet(
            session(
                packet_format=2026, session_type=15, formula=13, total_laps=20, uid=1
            )
        )
        race = self.reader.get_state(True).race
        self.assertEqual(race.ers.version, "f1_26")
        self.assertEqual(race.ers.deploy_mode, "boost")

    def test_participants_extracts_team_key_and_custom_livery_colour(self):
        self.assertEqual(len(participants(8, packet_format=2025)), 1284)
        self.reader.read_packet(
            participants(8, colours=[(20, 20, 20), (255, 128, 0)], packet_format=2025)
        )
        state = self.reader.get_state(True)
        self.assertEqual(state.team_key, "mclaren")
        self.assertEqual(state.team_color, "#ff8000")

        # Unknown custom team (My Team = 104) falls back to its saturated livery RGB.
        self.reader.read_packet(
            participants(104, colours=[(18, 18, 18), (0, 210, 190)], packet_format=2026)
        )
        custom_state = self.reader.get_state(True)
        self.assertIsNone(custom_state.team_key)
        self.assertEqual(custom_state.team_color, "#00d2be")

    def test_vsc_and_sc_preserve_clean_wear_rate_and_ers_baseline(self):
        self.reader.read_packet(
            session(
                packet_format=2026,
                session_type=15,
                track=7,
                length=5891,
                formula=13,
                total_laps=20,
                uid=1,
            )
        )
        # 2 clean green-flag laps with 6%/lap wear and 7.2 MJ harvest.
        for lap_num in (1, 2):
            base_wear = (lap_num - 1) * 6.0
            for distance in range(0, 5891, 200):
                wear = base_wear + (distance / 5891) * 6.0
                self.reader.read_packet(damage(wear / 2))
                self.reader.read_packet(
                    car_status(
                        store_j=2_000_000.0,
                        deploy_mode=1,
                        harvested_j=7_200_000.0,
                        deployed_j=7_100_000.0,
                        visual_compound=17,
                        packet_format=2026,
                    )
                )
                self.reader.read_packet(
                    lap(
                        lap_num,
                        distance,
                        last_ms=90000,
                        packet_format=2026,
                        delta_front_ms=500,
                        car_position=2,
                    )
                )
                self.reader.read_packet(motion(4.0, 3.0))
                self.reader.read_packet(
                    car_telemetry(220, 1.0, 0.2, 0.0, packet_format=2026)
                )
        self.reader.read_packet(
            lap(
                3,
                10,
                last_ms=90100,
                packet_format=2026,
                delta_front_ms=500,
                car_position=2,
            )
        )
        green = self.reader.get_state(True).race
        self.assertAlmostEqual(green.tyres.wear_per_lap_percent, 6.0, delta=0.5)
        self.assertEqual(green.ers.harvested_last_lap_mj, 7.2)

        # Deploy Safety Car on Lap 3 and 4: slow laps (1%/lap wear, 1.8 MJ harvest, 0.4s gap).
        self.reader.read_packet(
            session(
                packet_format=2026,
                session_type=15,
                track=7,
                length=5891,
                formula=13,
                total_laps=20,
                safety_car=1,
                uid=1,
            )
        )
        for lap_num in (3, 4):
            base_wear = 12.0 + (lap_num - 3) * 1.0
            for distance in range(0, 5891, 300):
                wear = base_wear + (distance / 5891) * 1.0
                self.reader.read_packet(damage(wear / 2))
                self.reader.read_packet(
                    car_status(
                        store_j=2_200_000.0,
                        deploy_mode=1,
                        harvested_j=1_800_000.0,
                        deployed_j=1_000_000.0,
                        visual_compound=17,
                        packet_format=2026,
                    )
                )
                self.reader.read_packet(
                    lap(
                        lap_num,
                        distance,
                        last_ms=135000,
                        packet_format=2026,
                        delta_front_ms=400,
                        car_position=2,
                    )
                )
                self.reader.read_packet(motion(2.0, 2.0))
                self.reader.read_packet(
                    car_telemetry(110, 0.4, 0.2, 0.0, packet_format=2026)
                )
        self.reader.read_packet(
            lap(
                5,
                10,
                last_ms=136000,
                packet_format=2026,
                delta_front_ms=400,
                car_position=2,
            )
        )
        under_sc = self.reader.get_state(True).race
        self.assertEqual(under_sc.safety_car, "sc")
        self.assertFalse(under_sc.ers.in_attack_window)
        self.assertEqual(under_sc.ers.action, "save")
        # Clean pre-SC wear rate and completed-lap ERS baseline must remain intact.
        self.assertAlmostEqual(under_sc.tyres.wear_per_lap_percent, 6.0, delta=0.5)
        self.assertEqual(under_sc.ers.harvested_last_lap_mj, 7.2)
        self.assertFalse(under_sc.lap_history[-1].is_clean)

    def test_red_flag_marks_interrupted_and_restart_laps_and_detects_compound_change(
        self,
    ):
        self.reader.read_packet(
            session(
                packet_format=2026,
                session_type=15,
                track=3,
                length=5412,
                formula=13,
                total_laps=20,
                uid=1,
            )
        )
        # Lap 1 on Medium tyres with low wear (3%).
        self.reader.read_packet(damage(1.5))
        self.reader.read_packet(
            car_status(2_400_000.0, visual_compound=17, packet_format=2026)
        )
        self.reader.read_packet(lap(1, 500, packet_format=2026))
        self.reader.read_packet(car_telemetry(200, 1.0, 0.0, 0.0, packet_format=2026))
        self.reader.read_packet(lap(2, 10, last_ms=93000, packet_format=2026))
        self.assertEqual(self.reader.get_state(True).race.lap_history[0].stint, 1)

        # Red Flag thrown on Lap 2 -> badge switches to red_flag.
        self.reader.read_packet(event(b"RDFL", packet_format=2026))
        rf_state = self.reader.get_state(True).race
        self.assertEqual(rf_state.safety_car, "red_flag")
        self.assertFalse(rf_state.ers.in_attack_window)

        # Driver swaps to Soft tyres (visual_compound=16) with only 2% wear drop (< 5% threshold).
        self.reader.read_packet(damage(0.5))
        self.reader.read_packet(
            car_status(3_600_000.0, visual_compound=16, packet_format=2026)
        )
        # Lap 2 finishes (interrupted -> dirty, new stint because compound changed to Soft).
        self.reader.read_packet(lap(3, 10, last_ms=140000, packet_format=2026))
        # Lights out on Lap 3 standing restart -> clears red_flag, marks Lap 3 dirty.
        self.reader.read_packet(event(b"LGOT", packet_format=2026))
        self.assertEqual(self.reader.get_state(True).race.safety_car, "none")
        self.reader.read_packet(lap(4, 10, last_ms=98000, packet_format=2026))
        # Lap 4 is the first clean green-flag lap of Stint 2.
        self.reader.read_packet(lap(5, 10, last_ms=91200, packet_format=2026))

        laps = self.reader.get_state(True).race.lap_history
        self.assertEqual(laps[1].stint, 2)
        self.assertFalse(laps[1].is_clean)  # Red Flag interrupted lap
        self.assertFalse(laps[2].is_clean)  # Standing restart lap after LGOT
        self.assertTrue(laps[3].is_clean)  # First clean racing lap after restart

    def test_red_flag_stays_active_while_driving_to_pits_and_clears_only_after_stop(
        self,
    ):
        self.reader.read_packet(
            session(
                packet_format=2026,
                session_type=15,
                track=7,
                length=5891,
                formula=13,
                total_laps=20,
                uid=1,
            )
        )
        self.reader.read_packet(lap(2, 800, packet_format=2026))
        self.reader.read_packet(event(b"RDFL", packet_format=2026))
        # Returning to pits at 120 km/h must NOT clear Red Flag prematurely.
        self.reader.read_packet(car_telemetry(120, 0.3, 0.0, 0.0, packet_format=2026))
        self.assertEqual(self.reader.get_state(True).race.safety_car, "red_flag")

        # Car comes to a halt on the grid/pits, then restarts without LGOT -> fallback clears.
        self.reader.read_packet(car_telemetry(0, 0.0, 0.0, 0.0, packet_format=2026))
        self.reader.read_packet(lap(3, 120, last_ms=145000, packet_format=2026))
        self.reader.read_packet(car_telemetry(95, 1.0, 0.0, 0.0, packet_format=2026))
        self.assertEqual(self.reader.get_state(True).race.safety_car, "none")

    def test_standing_start_negative_distance_and_early_lgot_mark_lap1_dirty(self):
        self.reader.read_packet(
            session(
                packet_format=2026,
                session_type=15,
                track=7,
                length=5891,
                formula=13,
                total_laps=20,
                uid=1,
            )
        )
        # LGOT fires before the first LapData packet, and car starts behind the line (< 0 m).
        self.reader.read_packet(event(b"LGOT", packet_format=2026))
        self.reader.read_packet(lap(1, -65, packet_format=2026))
        self.reader.read_packet(lap(1, 50, packet_format=2026))
        self.reader.read_packet(car_telemetry(180, 1.0, 0.0, 0.0, packet_format=2026))
        self.reader.read_packet(lap(2, 20, last_ms=97500, packet_format=2026))

        laps = self.reader.get_state(True).race.lap_history
        self.assertEqual(len(laps), 1)
        self.assertFalse(laps[0].is_clean)

    def test_f1_26_clipping_debounce_ignores_two_tick_mguk_lag_and_flashback_clears_ers(
        self,
    ):
        self.reader.read_packet(
            session(
                packet_format=2026,
                session_type=15,
                track=7,
                length=5891,
                formula=13,
                total_laps=20,
                uid=1,
            )
        )
        # Establish that MGU-K has delivered power on this lap.
        self.reader.read_packet(lap(1, 200, packet_format=2026))
        self.reader.read_packet(
            car_status(
                store_j=2_400_000.0,
                deploy_mode=1,
                packet_format=2026,
                mguk_power_w=350_000.0,
            )
        )
        self.reader.read_packet(car_telemetry(210, 1.0, 0.0, 0.0, packet_format=2026))

        # Two ticks of stale 0 W MGU-K on full throttle must NOT trigger false clipping.
        self.reader.read_packet(
            car_status(
                store_j=2_400_000.0,
                deploy_mode=1,
                packet_format=2026,
                mguk_power_w=0.0,
            )
        )
        for dist in (225, 250):
            self.reader.read_packet(lap(1, dist, packet_format=2026))
            self.reader.read_packet(
                car_telemetry(220, 1.0, 0.0, 0.0, packet_format=2026)
            )
        self.assertFalse(self.reader.get_state(True).race.ers.clipping_now)

        # Third consecutive tick confirms real clipping and backfills distance.
        self.reader.read_packet(lap(1, 275, packet_format=2026))
        self.reader.read_packet(car_telemetry(225, 1.0, 0.0, 0.0, packet_format=2026))
        self.assertTrue(self.reader.get_state(True).race.ers.clipping_now)

        # Finish Lap 1 -> Lap 2 has recorded clipping, then flashback to Lap 1 clears stale ERS stats.
        self.reader.read_packet(lap(2, 10, last_ms=91000, packet_format=2026))
        self.assertGreater(
            self.reader.get_state(True).race.ers.clipping_distance_last_lap_m, 0
        )
        self.reader.read_packet(lap(1, 100, packet_format=2026))
        after_fb = self.reader.get_state(True).race.ers
        self.assertEqual(after_fb.clipping_distance_last_lap_m, 0)
        self.assertIsNone(after_fb.net_last_lap_percent)
        self.assertEqual(after_fb.last_lap_trace, [])

    def test_monochrome_custom_livery_maps_to_mono_accent(self):
        self.reader.read_packet(
            participants(
                105, colours=[(14, 14, 14), (240, 240, 240)], packet_format=2026
            )
        )
        state = self.reader.get_state(True)
        self.assertEqual(state.team_key, "mono")
        self.assertIsNone(state.team_color)

    def test_f1_26_detects_high_speed_super_clipping_with_battery_above_zero(self):
        # Silverstone F1 26: car at 305 km/h full throttle with 42% battery.
        self.reader.read_packet(
            session(
                packet_format=2026,
                session_type=15,
                track=7,
                length=5891,
                formula=13,
                total_laps=20,
                uid=1,
            )
        )
        # First, normal 290+ km/h regulatory taper (0 W deploy, no harvest) must NOT flag clipping.
        self.reader.read_packet(
            car_status(
                store_j=1_680_000.0,  # 42%
                deploy_mode=1,
                harvested_j=4_000_000.0,
                packet_format=2026,
                mguk_power_w=350_000.0,
            )
        )
        self.reader.read_packet(lap(1, 3500, packet_format=2026))
        self.reader.read_packet(car_telemetry(260, 1.0, 0.0, 0.0, packet_format=2026))

        for dist in (3600, 3630, 3660, 3690):
            self.reader.read_packet(
                car_status(
                    store_j=1_680_000.0,
                    deploy_mode=1,
                    harvested_j=4_000_000.0,  # constant: not harvesting
                    packet_format=2026,
                    mguk_power_w=0.0,
                )
            )
            self.reader.read_packet(lap(1, dist, packet_format=2026))
            self.reader.read_packet(
                car_telemetry(305, 1.0, 0.0, 0.0, packet_format=2026)
            )
        self.assertFalse(self.reader.get_state(True).race.ers.clipping_now)

        # Now MGU-K switches to harvesting at 305 km/h full throttle (super clipping) with 42% store.
        harvest = 4_000_000.0
        for dist in (3720, 3750, 3780, 3810):
            harvest += 15_000.0  # +15 kJ per tick -> active regeneration
            self.reader.read_packet(
                car_status(
                    store_j=1_720_000.0,  # 43% (rising, far from 0%)
                    deploy_mode=1,
                    harvested_j=harvest,
                    packet_format=2026,
                    mguk_power_w=-75_000.0,
                )
            )
            self.reader.read_packet(lap(1, dist, packet_format=2026))
            self.reader.read_packet(
                car_telemetry(305, 1.0, 0.0, 0.0, packet_format=2026)
            )
        live_ers = self.reader.get_state(True).race.ers
        self.assertTrue(live_ers.clipping_now)
        self.assertEqual(live_ers.action, "save")

        self.reader.read_packet(lap(2, 10, last_ms=90500, packet_format=2026))
        after_lap = self.reader.get_state(True).race.ers
        self.assertGreaterEqual(after_lap.clipping_distance_last_lap_m, 90)
        self.assertTrue(any(pt.clipping for pt in after_lap.last_lap_trace))

    def test_known_and_learned_mod_track_lengths_identify_automatically(self):
        # Nurburgring in-game mod length (5074 m) is recognised automatically.
        self.reader.read_packet(
            session(packet_format=2026, session_type=15, track=7, length=5074, uid=1)
        )
        self.assertEqual(self.reader.get_state(True).track_id, "germany_nurburgring")

        # Any unrecognised mod track length (e.g. 4510 m) returns None until confirmed once,
        # after which it is remembered automatically across future sessions.
        self.reader.read_packet(
            session(packet_format=2026, session_type=15, track=4, length=4510, uid=2)
        )
        self.assertIsNone(self.reader.get_state(True).track_id)
        self.assertTrue(
            self.reader.remember_mod_track("germany_hockenheim", persist=False)
        )
        self.assertEqual(self.reader.get_state(True).track_id, "germany_hockenheim")

        # New session on the same mod length now identifies automatically.
        self.reader.read_packet(
            session(packet_format=2026, session_type=15, track=4, length=4510, uid=3)
        )
        self.assertEqual(self.reader.get_state(True).track_id, "germany_hockenheim")

    def test_live_mid_lap_updates_turn_metrics_and_live_battery_trace(self):
        self.reader.read_packet(
            session(
                packet_format=2026,
                session_type=15,
                track=7,
                length=5891,
                formula=13,
                total_laps=20,
                uid=1,
            )
        )
        # Complete Lap 1 cleanly.
        for distance in range(0, 5891, 40):
            self.reader.read_packet(damage((distance / 5891) * 2.5))
            self.reader.read_packet(
                car_status(2_400_000.0, deploy_mode=1, packet_format=2026)
            )
            self.reader.read_packet(lap(1, distance, packet_format=2026))
            self.reader.read_packet(motion(4.0, 3.0))
            self.reader.read_packet(
                car_telemetry(180, 0.8, 0.4, 0.0, packet_format=2026)
            )
        self.reader.read_packet(lap(2, 10, last_ms=90000, packet_format=2026))
        after_lap1 = self.reader.get_state(True).race
        self.assertGreater(len(after_lap1.ers.last_lap_trace), 10)
        self.assertEqual(after_lap1.ers.live_trace, [])
        # With only 1 clean lap, pace loss is None for all turns.
        self.assertTrue(all(m.time_loss_s is None for m in after_lap1.turn_metrics))

        # Drive halfway through Lap 2 slower through early turns -> pace loss & live_trace update live mid-lap!
        for distance in range(20, 2600, 40):
            self.reader.read_packet(damage(2.5 + (distance / 5891) * 2.5))
            self.reader.read_packet(
                car_status(2_000_000.0, deploy_mode=1, packet_format=2026)
            )
            self.reader.read_packet(lap(2, distance, packet_format=2026))
            self.reader.read_packet(motion(4.0, 3.0))
            self.reader.read_packet(
                car_telemetry(140, 0.7, 0.4, 0.0, packet_format=2026)
            )
        mid_lap2 = self.reader.get_state(True).race
        self.assertGreater(len(mid_lap2.ers.live_trace), 5)
        self.assertGreater(len(mid_lap2.ers.last_lap_trace), 10)
        self.assertGreater(len(mid_lap2.ers.avg_lap_trace), 10)
        self.assertTrue(any(m.time_loss_s is not None for m in mid_lap2.turn_metrics))

    def test_avg_lap_trace_averages_clean_laps_and_rolls_back_on_flashback(self):
        self.reader.read_packet(
            session(
                packet_format=2026,
                session_type=15,
                track=7,
                length=5891,
                formula=13,
                total_laps=20,
                uid=1,
            )
        )
        # Lap 1: 80% store across the lap.
        for distance in range(200, 5800, 200):
            self.reader.read_packet(
                car_status(3_200_000.0, deploy_mode=1, packet_format=2026)
            )
            self.reader.read_packet(lap(1, distance, packet_format=2026))
            self.reader.read_packet(
                car_telemetry(220, 0.8, 0.0, 0.0, packet_format=2026)
            )
        self.reader.read_packet(lap(2, 10, last_ms=90000, packet_format=2026))
        # Lap 2: 40% store across the lap -> average should be 60%.
        for distance in range(200, 5800, 200):
            self.reader.read_packet(
                car_status(1_600_000.0, deploy_mode=1, packet_format=2026)
            )
            self.reader.read_packet(lap(2, distance, packet_format=2026))
            self.reader.read_packet(
                car_telemetry(220, 0.8, 0.0, 0.0, packet_format=2026)
            )
        self.reader.read_packet(lap(3, 10, last_ms=90000, packet_format=2026))
        after_lap2 = self.reader.get_state(True).race.ers
        self.assertGreater(len(after_lap2.avg_lap_trace), 10)
        self.assertAlmostEqual(
            after_lap2.avg_lap_trace[5].store_percent, 60.0, places=1
        )
        self.assertAlmostEqual(
            after_lap2.last_lap_trace[5].store_percent, 40.0, places=1
        )

        # Flashback to lap 2 -> drops lap 2 from average, restoring lap 1's 80%.
        self.reader.read_packet(lap(2, 100, packet_format=2026))
        after_flashback = self.reader.get_state(True).race.ers
        self.assertAlmostEqual(
            after_flashback.avg_lap_trace[5].store_percent, 80.0, places=1
        )

    def test_setup_change_on_start_straight_keeps_first_tt_lap_usable(self):
        self.reader.read_packet(
            session(
                packet_format=2026,
                session_type=18,
                track=7,
                length=5891,
                formula=13,
                uid=1,
            )
        )
        self.reader.read_packet(setup(front_wing=45))
        self.reader.read_packet(lap(1, 50, packet_format=2026))
        self.reader.read_packet(motion(4.0, 3.0))
        self.reader.read_packet(car_telemetry(260, 1.0, 0.0, 0.0, packet_format=2026))

        # Delayed Packet 5 with the new garage setup lands at 120m (<5% of 5891m): lap stays usable!
        self.reader.read_packet(lap(1, 120, packet_format=2026))
        self.reader.read_packet(setup(front_wing=43))
        self.assertTrue(self.reader.lap_is_usable)
        for distance in range(200, 5850, 200):
            self.reader.read_packet(lap(1, distance, packet_format=2026))
            self.reader.read_packet(motion(4.0, 3.0))
            self.reader.read_packet(
                car_telemetry(200, 0.8, 0.2, 0.0, packet_format=2026)
            )
        self.reader.read_packet(lap(2, 10, last_ms=93200, packet_format=2026))
        self.assertEqual(len(self.reader.session.laps), 1)
        self.assertAlmostEqual(self.reader.session.laps[0].time, 93.2, places=2)

        # Changing setup mid-lap (>5% of lap) still discards that mixed lap.
        self.reader.read_packet(lap(2, 2000, packet_format=2026))
        self.reader.read_packet(setup(front_wing=41))
        self.assertFalse(self.reader.lap_is_usable)

    def test_tt_garage_or_pre_line_status_does_not_drop_first_lap(self):
        def lap_with_status(
            number: int,
            distance: float,
            pit_status: int = 0,
            driver_status: int = 1,
            last_ms: int = 0,
        ) -> bytes:
            values = (
                [last_ms, round(max(distance, 0) * 20)]
                + [0, 0, 0, 0, 0, 0, 0, 0]
                + [distance, 0.0, 0.0]
                + [1, number, pit_status]
                + [0] * 9
                + [driver_status, 2]
                + [0] * 6
            )
            return make_packet(
                2026,
                2,
                for_player(2026, LAP_DATA.pack(*values[:33]), LAP_DATA.size) + b"\0\0",
            )

        self.reader.read_packet(
            session(
                packet_format=2026,
                session_type=18,
                track=3,
                length=5412,
                formula=13,
                uid=1,
            )
        )
        # In the TT garage before clicking Flying Lap: lap_number is already 1, on_track is False.
        self.reader.read_packet(lap_with_status(1, 120, pit_status=2, driver_status=0))
        self.assertFalse(self.reader.lap_is_usable)

        # Spawn on the flying lap approach before the line, then drive Lap 1 cleanly.
        self.reader.read_packet(lap_with_status(1, -250, pit_status=0, driver_status=1))
        self.assertTrue(self.reader.lap_is_usable)
        for distance in range(0, 5400, 150):
            self.reader.read_packet(
                lap_with_status(1, distance, pit_status=0, driver_status=1)
            )
            self.reader.read_packet(motion(4.0, 3.0))
            self.reader.read_packet(
                car_telemetry(200, 0.8, 0.2, 0.0, packet_format=2026)
            )
        self.reader.read_packet(
            lap_with_status(2, 10, pit_status=0, driver_status=1, last_ms=90450)
        )
        self.assertEqual(len(self.reader.session.laps), 1)
        self.assertEqual(self.reader.session.laps[0].lap_number, 1)
        self.assertAlmostEqual(self.reader.session.laps[0].time, 90.45, places=2)
        self.assertTrue(self.reader.session.laps[0].is_clean)

        # Return to TT garage after Lap 1, change setup, spawn on Lap 2, and receive
        # delayed Packet 5 past 5% of track length (400m on 5412m): Lap 2 stays usable.
        self.reader.read_packet(setup(front_wing=45))
        self.reader.read_packet(lap_with_status(2, 120, pit_status=2, driver_status=0))
        self.reader.read_packet(lap_with_status(2, -200, pit_status=0, driver_status=1))
        for distance in range(0, 450, 100):
            self.reader.read_packet(
                lap_with_status(2, distance, pit_status=0, driver_status=1)
            )
            self.reader.read_packet(motion(4.0, 3.0))
            self.reader.read_packet(
                car_telemetry(220, 1.0, 0.1, 0.0, packet_format=2026)
            )
        self.reader.read_packet(setup(front_wing=48))
        self.assertTrue(self.reader.lap_is_usable)
        for distance in range(500, 5400, 150):
            self.reader.read_packet(
                lap_with_status(2, distance, pit_status=0, driver_status=1)
            )
            self.reader.read_packet(motion(4.0, 3.0))
            self.reader.read_packet(
                car_telemetry(200, 0.8, 0.2, 0.0, packet_format=2026)
            )
        self.reader.read_packet(
            lap_with_status(3, 10, pit_status=0, driver_status=1, last_ms=89800)
        )
        self.assertEqual(len(self.reader.session.laps), 2)
        self.assertEqual(self.reader.session.laps[1].lap_number, 2)
        self.assertAlmostEqual(self.reader.session.laps[1].time, 89.8, places=2)

    def test_race_mfd_adjustment_preserves_cumulative_stint_turn_metrics(self):
        def setup_with(brake_bias: int = 55, diff_on: int = 80) -> bytes:
            car = CAR_SETUP.pack(
                31,
                25,
                diff_on,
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
                brake_bias,
                50,
                22.0,
                22.1,
                28.5,
                28.6,
                0,
                10.0,
            )
            return make_packet(
                2026, 5, for_player(2026, car, CAR_SETUP.size) + bytes(4)
            )

        self.reader.read_packet(
            session(
                packet_format=2026,
                session_type=15,
                length=5543,
                total_laps=11,
                uid=1,
            )
        )
        self.reader.read_packet(setup_with(brake_bias=55, diff_on=80))
        for distance in range(0, 5543, 50):
            if distance == 1500:
                self.reader.read_packet(setup_with(brake_bias=54, diff_on=75))
            self.reader.read_packet(damage((distance / 5543) * 3.0))
            self.reader.read_packet(lap(1, distance, packet_format=2026))
            self.reader.read_packet(motion(4.0, 3.0))
            self.reader.read_packet(
                car_telemetry(150, 1.0, 0.5, 0.0, packet_format=2026)
            )
        self.reader.read_packet(lap(2, 10, last_ms=92000, packet_format=2026))
        race = self.reader.get_state(True).race
        self.assertEqual(len(self.reader.stint_turn_tables), 1)
        self.assertGreater(len(race.turn_metrics), 0)
        self.assertTrue(any((m.wear_delta_percent or 0) > 0 for m in race.turn_metrics))


if __name__ == "__main__":
    unittest.main()
