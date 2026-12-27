"""Listen to the UDP telemetry of the game and summarise how the car behaves.

Packet layouts follow EA's "Data Output from F1 25: 2026 Season Pack" v1.2 (format 2026) and the
F1 25 specification (format 2025). Wheel arrays are always ordered RL, RR, FL, FR.
"""

import asyncio
import bisect
import math
import socket
import statistics
import struct
from collections import deque

from pydantic import BaseModel

from src.data_loader import load_mod_track_lengths, load_turns, save_mod_track_lengths
from src.lap_analysis import (
    CORNERING_STEER,
    MEDIUM_CORNER_LIMIT,
    PEDAL_PRESSED,
    SLOW_CORNER_LIMIT,
    SPEED_POINT_METRES,
    WHEEL_LOCK_SLIP,
    WHEEL_SPIN_SLIP,
    average_laps,
    compare_with_fastest,
    measure_handling,
    measure_segments,
    resample_lap,
)
from src.models import (
    ErsLapPoint,
    ErsTracePoint,
    GameVersion,
    Mode,
    SetupSliders,
    TrackProfile,
    Weather,
    snap_slider,
)
from src.ers_f1_25 import ERS_MODE_NAMES_25, compute_ers_advice_f1_25
from src.ers_f1_26 import ERS_MODE_NAMES_26, compute_ers_advice_f1_26
from src.race_analysis import (
    SAFETY_CAR_NAMES,
    VISUAL_COMPOUND_NAMES,
    WEATHER_NAMES,
    RaceLapPoint,
    RaceState,
    TyreSummary,
    WeatherStep,
    compute_race_turn_metrics,
    joules_to_mj,
    joules_to_percent,
    summarize_weather_forecast,
)
from src.sessions import LapRecord, LapView, Session, TelemetrySummary, make_trace

UDP_HOST = "127.0.0.1"
# The game sends to 20777, where F1 Sound Bridge listens. It forwards every packet to this port.
UDP_PORT = 20778
RECEIVE_BUFFER_BYTES = (
    4_000_000  # holds the packets that arrive while the server is busy
)

HEADER = struct.Struct("<HBBBBBQfIIBB")
SESSION_START = struct.Struct("<BbbBHBbB")  # weather ... formula
SESSION_SAFETY_CAR_OFFSET = 124  # after session header fields and 21 marshal zones
WEATHER_FORECAST_COUNT_OFFSET = 126
WEATHER_FORECAST_SAMPLE = struct.Struct("<BBBbbbbB")
LAP_DATA = struct.Struct("<IIHBHBHBHBfffBBBBBBBBBBBBBBBHHBfB")
CAR_SETUP = struct.Struct("<BBBBffffBBBBBBBBBffffBf")
CAR_STATUS_PREFIX = struct.Struct(
    "<BBBBBfffHHBBHBBBbfffBff"
)  # 50 bytes up to MGU-H harvest
CAR_STATUS_TAIL = struct.Struct("<fB")  # ersDeployedThisLap, networkPaused
CAR_STATUS_CARS = {2025: 22, 2026: 24}
PARTICIPANT_CARS = {2025: 22, 2026: 24}
CAR_DAMAGE_WEAR = struct.Struct("<4f")
CAR_DAMAGE_SIZE = 46
CAR_TELEMETRY_START = struct.Struct(
    "<HfffBbHBBH4H4B4B"
)  # speed ... inner tyre temperatures
CAR_TELEMETRY_SIZE = {
    2025: 60,
    2026: 59,
}  # 2026 stores the engine temperature in one byte
MOTION_EX = struct.Struct("<61f")

PACKET_SESSION, PACKET_LAP, PACKET_EVENT, PACKET_PARTICIPANTS, PACKET_SETUPS = (
    1,
    2,
    3,
    4,
    5,
)
PACKET_TELEMETRY, PACKET_STATUS, PACKET_DAMAGE, PACKET_MOTION_EX = 6, 7, 10, 13

# EA Sports F1 25 / 26 m_teamId -> frontend accent preset key.
TEAM_ACCENT_KEYS: dict[int, str] = {
    0: "mercedes",
    1: "ferrari",
    2: "redbull",
    3: "williams",
    4: "aston",
    5: "alpine",
    6: "rb",
    7: "haas",
    8: "mclaren",
    9: "sauber",
    185: "mercedes",
    186: "ferrari",
    187: "redbull",
    188: "williams",
    189: "aston",
    190: "alpine",
    191: "rb",
    192: "haas",
    193: "mclaren",
    194: "sauber",
}

TIME_TRIAL_SESSION = 18
RACE_SESSIONS = (15, 16, 17)  # Race, Race 2 (Sprint), Race 3
FORMULA_2026 = 13
FIRST_WET_WEATHER = 3  # 3 = light rain, 4 = heavy rain, 5 = storm

# Track id sent by the game -> track_id in tracks.csv
GAME_TRACKS = {
    0: "australia",
    2: "china",
    3: "bahrain",
    4: "spain",
    5: "monaco",
    6: "canada",
    7: "silverstone",
    9: "hungary",
    10: "spa",
    11: "monza",
    12: "singapore",
    13: "japan",
    14: "abudhabi",
    15: "usa",
    16: "brazil",
    17: "austria",
    19: "mexico",
    20: "azerbaijan",
    26: "netherlands",
    27: "imola",
    29: "saudi_arabia",
    30: "miami",
    31: "las_vegas",
    32: "qatar",
    42: "madrid",
}
# Built-in real in-game UDP m_trackLength values for known mods whose spline differs by >1% from FIA length.
KNOWN_MOD_LENGTHS: dict[int, str] = {
    5074: "germany_nurburgring",
}
KNOWN_MOD_LENGTH_MARGIN_M = 15

LENGTH_TOLERANCE = (
    0.01  # a bigger difference means that a mod replaced the official track
)
AMBIGUOUS_LENGTH_GAP = (
    0.003  # two mods closer than this cannot be told apart by length alone
)
LOOSE_LENGTH_TOLERANCE = 0.03  # still the official track when no mod fits better

LAPS_IN_SUMMARY = 3
ERS_TRACE_BUCKETS = 48
CLIP_MIN_TICKS = 3  # consecutive 60 Hz ticks (~50 ms) to reject braking-exit MGU-K lag
LIVE_UPDATE_METRES = 50  # how often the live view is measured again
LARGEST_GAP_METRES = (
    25  # with a bigger hole in the samples, that part of the track was not driven
)
# Sliders adjusted live on the MFD or automatically by tyre compound swaps during a race.
RACE_LIVE_SLIDERS = frozenset(
    {
        "brake_bias",
        "diff_on_throttle",
        "fl_pressure",
        "fr_pressure",
        "rl_pressure",
        "rr_pressure",
    }
)


class LapTables(BaseModel):
    """The last laps of the driver, split at the turns in data/tracks. Mean of the laps in the summary."""

    turns: list[dict]
    segments: list[dict]
    comparison: list[dict] = (
        []
    )  # usual and best pass through every turn, plus consistency over this setup
    history: list[dict] = (
        []
    )  # compact summary of earlier setup blocks tried in this session
    stint_deltas: list[dict] = (
        []
    )  # turn-by-turn deltas between the latest setup block and the previous one


class TelemetryState(BaseModel):
    listening: bool  # False when another program is using the port
    receiving: bool
    version: GameVersion | None
    track_id: str | None
    track_length: int = 0
    mode: Mode | None
    weather: Weather | None
    lap_progress: float | None  # 0 to 1 around the lap
    lap_time: float  # seconds since the start of this lap
    last_lap: float | None
    setup: SetupSliders | None
    live: LapView  # the lap being driven, so far
    latest_turn: str | None
    session_laps: int  # complete laps in the session. The interface asks for them when this changes
    team_key: str | None = None
    team_color: str | None = None
    race: RaceState | None = None


def identify_track(
    game_track_id: int,
    length_metres: int,
    tracks: dict[str, TrackProfile],
    mod_lengths: dict[str, str] | None = None,
) -> str | None:
    """Return our track id. Mods reuse the id of the track they replace, so the length decides.

    None means a mod track that the app does not know yet.
    """

    def length_error(track: TrackProfile) -> float:
        return abs(track.length_km * 1000 - length_metres) / length_metres

    if not length_metres:
        return None
    if mod_lengths:
        learned = mod_lengths.get(
            f"{game_track_id}:{length_metres}"
        ) or mod_lengths.get(str(length_metres))
        if learned and learned in tracks:
            return learned
    official = GAME_TRACKS.get(game_track_id)
    if official and length_error(tracks[official]) <= LENGTH_TOLERANCE:
        return official
    for known_len, known_id in KNOWN_MOD_LENGTHS.items():
        if (
            known_id in tracks
            and abs(length_metres - known_len) <= KNOWN_MOD_LENGTH_MARGIN_M
        ):
            return known_id
    matching_mods = sorted(
        (
            track
            for track in tracks.values()
            if track.is_mod and length_error(track) <= LENGTH_TOLERANCE
        ),
        key=lambda track: (length_error(track), track.track_id),
    )
    if len(matching_mods) == 1:
        return matching_mods[0].track_id
    if len(matching_mods) > 1:
        gap = length_error(matching_mods[1]) - length_error(matching_mods[0])
        return matching_mods[0].track_id if gap >= AMBIGUOUS_LENGTH_GAP else None
    return (
        official
        if official and length_error(tracks[official]) <= LOOSE_LENGTH_TOLERANCE
        else None
    )


def summarise_laps(laps: list[dict]) -> TelemetrySummary:
    samples = [sample for lap in laps for sample in lap["samples"]]

    def balance(slowest: float, fastest: float) -> float | None:
        values = [
            sample["front_slip"] - sample["rear_slip"]
            for sample in samples
            if abs(sample["steer"]) > CORNERING_STEER
            and slowest <= sample["speed"] < fastest
        ]
        return round(statistics.fmean(values), 2) if len(values) > 20 else None

    def share(pedal: str, slip: str, limit: float) -> float:
        pressed = [sample for sample in samples if sample[pedal] > PEDAL_PRESSED]
        return (
            round(
                100 * sum(sample[slip] > limit for sample in pressed) / len(pressed), 1
            )
            if pressed
            else 0.0
        )

    wear = None
    # Wear goes down after a tyre change, and then the difference means nothing.
    differences = [
        [end - start for start, end in zip(lap["wear_start"], lap["wear_end"])]
        for lap in laps
        if lap["wear_start"] and lap["wear_end"]
    ]
    differences = [lap_wear for lap_wear in differences if min(lap_wear) >= 0]
    if differences:
        wear = [round(statistics.fmean(wheel), 2) for wheel in zip(*differences)]
        wear = [wear[2], wear[3], wear[0], wear[1]]

    temperatures = [
        round(statistics.fmean(wheel))
        for wheel in zip(*(sample["temperatures"] for sample in samples))
    ]
    return TelemetrySummary(
        lap_times=[lap["time"] for lap in laps if lap["time"]],
        balance_slow=balance(50, SLOW_CORNER_LIMIT),
        balance_medium=balance(SLOW_CORNER_LIMIT, MEDIUM_CORNER_LIMIT),
        balance_fast=balance(MEDIUM_CORNER_LIMIT, 1000),
        wheel_spin_percent=share("throttle", "rear_ratio", WHEEL_SPIN_SLIP),
        front_lock_percent=share("brake", "front_ratio", WHEEL_LOCK_SLIP),
        rear_lock_percent=share("brake", "rear_ratio", WHEEL_LOCK_SLIP),
        top_speed=max(sample["speed"] for sample in samples),
        tyre_temperatures=[
            temperatures[2],
            temperatures[3],
            temperatures[0],
            temperatures[1],
        ],
        tyre_wear_per_lap=wear,
    )


class TelemetryReader:
    """Keeps the latest state of the player's car, one packet at a time."""

    def __init__(
        self,
        tracks: dict[str, TrackProfile],
        mod_lengths: dict[str, str] | None = None,
    ):
        self.tracks = tracks
        self.mod_lengths = (
            dict(mod_lengths) if mod_lengths is not None else load_mod_track_lengths()
        )
        self.session = None
        self.listening = False
        self.packet_count = 0
        self.session_uid = None
        self.selected_track_id: str | None = None
        self.reset()

    def set_selected_track(self, track_id: str | None) -> None:
        """Remember the track chosen in the UI as fallback when UDP cannot identify a mod."""
        self.selected_track_id = track_id
        self._race_dirty = True
        if self.track_id is None and self.samples and self.track_length:
            self.update_live_view()

    def remember_mod_track(self, track_id: str, persist: bool = True) -> bool:
        """Bind the current unrecognised mod track length to track_id and remember it."""
        if (
            self.track_length <= 0
            or track_id not in self.tracks
            or not self.tracks[track_id].is_mod
        ):
            return False
        entries = {str(self.track_length): track_id}
        if self.game_track_id is not None:
            entries[f"{self.game_track_id}:{self.track_length}"] = track_id
        self.mod_lengths.update(entries)
        if persist:
            save_mod_track_lengths(entries)
        self.track_id = track_id
        self.selected_track_id = track_id
        if self.session is not None:
            self.session.track_id = track_id
        self._race_dirty = True
        if self.samples:
            self.update_live_view()
        return True

    def effective_track_id(self) -> str | None:
        if self.track_id is not None:
            return self.track_id
        if self.selected_track_id and self.selected_track_id in self.tracks:
            chosen = self.tracks[self.selected_track_id]
            if chosen.is_mod and not chosen.is_custom:
                return chosen.track_id
        return None

    def reset(self) -> None:
        self.version = self.track_id = self.mode = self.weather = None
        self.is_race_session = False
        self.team_key: str | None = None
        self.team_color: str | None = None
        self.game_track_id: int | None = None
        self.track_length = 0
        self.total_laps = 0
        self.weather_code = 0
        self.safety_car_status = 0
        self.red_flag_active = False
        self.red_flag_stopped = False
        self.pending_restart_lap = False
        self._race_cache: RaceState | None = None
        self._race_dirty = True
        self.weather_forecast: list[WeatherStep] = []
        self.setup = None
        self.summary = None  # the last complete laps with this setup, for the engineer
        self.laps = deque(maxlen=LAPS_IN_SUMMARY)
        self.lap_number = None
        self.lap_distance = 0.0
        self.lap_time = 0.0
        self.last_lap = None
        self.motion = None
        self.wear = None
        self.on_track = False
        self.left_garage_pending_setup = False
        self.ers_store_pct: float | None = None
        self.ers_deploy_mode_code = 1
        self.ers_harvested_mguk_mj = 0.0
        self.ers_harvested_mguk_j: float | None = None
        self.ers_harvesting_now = False
        self.ers_harvested_mguh_mj = 0.0
        self.ers_harvested_mj = 0.0
        self.ers_deployed_mj = 0.0
        self.ers_peak_harvested_this_lap_mj = 0.0
        self.ers_peak_deployed_this_lap_mj = 0.0
        self.ers_harvest_limit_mj: float | None = None
        self.ers_mguk_power_w: float | None = None
        self.ers_mguk_saw_positive = False
        self.ers_lap_start_pct: float | None = None
        self.ers_min_store_this_lap_pct: float | None = None
        self.ers_clipping_distance_this_lap_m = 0.0
        self.ers_clipping_now = False
        self.ers_clip_streak = 0
        self.ers_pending_clip_m = 0.0
        self.ers_pending_clip_buckets: set[int] = set()
        self.ers_hit_ceiling_this_lap = False
        self.ers_trace_buckets: dict[int, tuple[float, bool]] = {}
        self.ers_clean_traces: list[tuple[int, dict[int, tuple[float, bool]]]] = []
        self.ers_avg_lap_trace: list[ErsTracePoint] = []
        self.ers_lap_history: list[ErsLapPoint] = []
        self._reset_ers_last_lap()
        self.delta_to_car_ahead_s: float | None = None
        self.last_ers_sample_distance: float | None = None
        self.tyre_compound = "unknown"
        self.stint_compound: str | None = None
        self.tyre_age_laps = 0
        self.stint_number = 1
        self.race_laps: list[RaceLapPoint] = []
        self.stint_turn_tables: list[tuple[int, list[dict]]] = []
        self.stint_clean_wear_rates: list[tuple[int, float]] = []
        self.start_lap()

    def _reset_ers_last_lap(self) -> None:
        self.ers_harvested_last_lap_mj: float | None = None
        self.ers_deployed_last_lap_mj: float | None = None
        self.ers_net_last_lap_pct: float | None = None
        self.ers_min_store_last_lap_pct: float | None = None
        self.ers_clipping_distance_last_lap_m = 0
        self.ers_hit_ceiling_last_lap = False
        self.ers_last_lap_trace: list[ErsTracePoint] = []

    def clear_live_view(self) -> None:
        self.live = LapView()
        self.latest_turn = None
        self.live_distance = 0.0

    def start_lap(self) -> None:
        self.samples = []
        self.clear_live_view()
        self.wear_start = self.wear
        self.ers_lap_start_pct = self.ers_store_pct
        self.ers_min_store_this_lap_pct = self.ers_store_pct
        self.ers_peak_harvested_this_lap_mj = 0.0
        self.ers_peak_deployed_this_lap_mj = 0.0
        self.ers_clipping_distance_this_lap_m = 0.0
        self.ers_clipping_now = False
        self.ers_clip_streak = 0
        self.ers_pending_clip_m = 0.0
        self.ers_pending_clip_buckets = set()
        self.ers_hit_ceiling_this_lap = False
        self.ers_trace_buckets = {}
        self.ers_mguk_saw_positive = False
        self.ers_harvested_mguk_j = None
        self.ers_harvesting_now = False
        self.last_ers_sample_distance = None
        self.lap_is_usable = True
        self.lap_had_safety_car = (
            self.safety_car_status in (1, 2, 3) or self.red_flag_active
        )
        self.lap_had_standing_start = self.pending_restart_lap
        self.pending_restart_lap = False
        self.lap_had_pit = False
        self._race_dirty = True

    def read_packet(self, data: bytes) -> None:
        """Update the state. Unknown formats and broken packets are ignored."""
        if len(data) < HEADER.size:
            return
        header = HEADER.unpack_from(data)
        packet_format, packet_id, session_uid, player = (
            header[0],
            header[5],
            header[6],
            header[10],
        )
        if packet_format not in CAR_TELEMETRY_SIZE:
            return
        if session_uid != self.session_uid:
            self.session_uid = session_uid
            self.reset()
        self.packet_count += 1

        body = memoryview(data)[HEADER.size :]
        try:
            if packet_id == PACKET_SESSION:
                self.read_session(body)
            elif packet_id == PACKET_LAP:
                self.read_lap(LAP_DATA.unpack_from(body, player * LAP_DATA.size))
            elif packet_id == PACKET_EVENT:
                self.read_event(body)
            elif packet_id == PACKET_PARTICIPANTS:
                self.read_participants(body, packet_format, player)
            elif packet_id == PACKET_SETUPS:
                self.read_setup(CAR_SETUP.unpack_from(body, player * CAR_SETUP.size))
            elif packet_id == PACKET_TELEMETRY:
                self.read_telemetry(
                    CAR_TELEMETRY_START.unpack_from(
                        body, player * CAR_TELEMETRY_SIZE[packet_format]
                    )
                )
            elif packet_id == PACKET_STATUS:
                self.read_status(body, packet_format, player)
            elif packet_id == PACKET_DAMAGE:
                self.wear = CAR_DAMAGE_WEAR.unpack_from(body, player * CAR_DAMAGE_SIZE)
                self.wear_start = self.wear_start or self.wear
                self._race_dirty = True
            elif packet_id == PACKET_MOTION_EX:
                self.motion = MOTION_EX.unpack_from(body)
        except (
            struct.error,
            ValueError,
        ):  # too short, or with values that are not numbers
            return

    def read_session(self, body: memoryview) -> None:
        weather, _, _, total_laps, length, session_type, game_track_id, formula = (
            SESSION_START.unpack_from(body)
        )
        self.game_track_id = game_track_id
        self.track_length = length
        self.total_laps = total_laps
        self.weather_code = weather
        self.track_id = identify_track(
            game_track_id, length, self.tracks, self.mod_lengths
        )
        self.version = "f1_26" if formula == FORMULA_2026 else "f1_25"
        self.mode = "tt" if session_type == TIME_TRIAL_SESSION else "race"
        self.is_race_session = session_type in RACE_SESSIONS
        self.weather = "wet" if weather >= FIRST_WET_WEATHER else "dry"
        if len(body) > WEATHER_FORECAST_COUNT_OFFSET:
            self.safety_car_status = body[SESSION_SAFETY_CAR_OFFSET]
            if self.safety_car_status in (1, 2, 3):
                self.lap_had_safety_car = True
            count = min(body[WEATHER_FORECAST_COUNT_OFFSET], 64)
            offset = WEATHER_FORECAST_COUNT_OFFSET + 1
            matching: list[WeatherStep] = []
            fallback: list[WeatherStep] = []
            for index in range(count):
                sample_offset = offset + index * WEATHER_FORECAST_SAMPLE.size
                if sample_offset + WEATHER_FORECAST_SAMPLE.size > len(body):
                    break
                s_type, mins, s_weather, track_temp, _, _, _, rain_pct = (
                    WEATHER_FORECAST_SAMPLE.unpack_from(body, sample_offset)
                )
                step = WeatherStep(
                    time_offset_min=mins,
                    weather=WEATHER_NAMES.get(s_weather, "clear"),
                    rain_percent=rain_pct,
                    track_temp_c=track_temp,
                )
                fallback.append(step)
                if s_type == session_type:
                    matching.append(step)
            self.weather_forecast = summarize_weather_forecast(matching or fallback)
        session = Session(
            version=self.version, track_id=self.track_id, session_type=session_type
        )
        if (
            self.session is None
            or self.session.model_copy(update={"laps": []}) != session
        ):
            self.session = session
        self._race_dirty = True

    def read_event(self, body: memoryview) -> None:
        """Handle Packet 3 events relevant to race neutralizations (RDFL, LGOT)."""
        if len(body) < 4:
            return
        code = bytes(body[:4])
        if code == b"RDFL":
            self.red_flag_active = True
            self.red_flag_stopped = False
            self.lap_had_safety_car = True
            self.pending_restart_lap = True
            self.ers_clipping_now = False
            self.ers_clip_streak = 0
            self.ers_pending_clip_m = 0.0
            self.ers_pending_clip_buckets = set()
            self._race_dirty = True
        elif code == b"LGOT":
            # Lights out on initial standing start or standing restart after Red Flag.
            self.red_flag_active = False
            self.red_flag_stopped = False
            if self.lap_number is None:
                # First Packet 2 has not arrived yet; preserve for the initial start_lap().
                self.pending_restart_lap = True
            else:
                self.lap_had_standing_start = True
                self.pending_restart_lap = False
            self._race_dirty = True

    def read_participants(
        self, body: memoryview, packet_format: int, player: int
    ) -> None:
        """Read the player's team id and livery RGB colours from Packet 4."""
        cars = PARTICIPANT_CARS.get(packet_format)
        if not cars or len(body) < 1:
            return
        payload_len = len(body) - 1
        if payload_len == cars * 57:
            stride = 57
            offset = 1 + player * stride
            if offset + stride > len(body):
                return
            team_id = body[offset + 3]
            num_colours = min(body[offset + 44], 4)
            colour_offset = offset + 45
        elif payload_len == cars * 60:
            stride = 60
            offset = 1 + player * stride
            if offset + stride > len(body):
                return
            team_id = struct.unpack_from("<H", body, offset + 5)[0]
            num_colours = min(body[offset + 47], 4)
            colour_offset = offset + 48
        else:
            return

        self.team_key = TEAM_ACCENT_KEYS.get(team_id)
        best_hex: str | None = None
        best_chroma = 24  # ignore near-black/white/grey base coats
        for index in range(num_colours):
            pos = colour_offset + index * 3
            if pos + 3 > offset + stride:
                break
            red, green, blue = body[pos], body[pos + 1], body[pos + 2]
            chroma = max(red, green, blue) - min(red, green, blue)
            if chroma > best_chroma:
                best_chroma = chroma
                best_hex = f"#{red:02x}{green:02x}{blue:02x}"
        self.team_color = best_hex
        if self.team_key is None and num_colours > 0 and best_hex is None:
            # Neutral monochrome livery (black/white/silver) maps cleanly to Graphite.
            self.team_key = "mono"

    def read_status(self, body: memoryview, packet_format: int, player: int) -> None:
        cars = CAR_STATUS_CARS.get(packet_format)
        if not cars:
            return
        if len(body) == cars * 55:
            stride = 55
        elif len(body) == cars * 59:
            stride = 59
        else:
            return
        offset = player * stride
        if offset + stride > len(body):
            return
        prefix = CAR_STATUS_PREFIX.unpack_from(body, offset)
        deployed_j, _ = CAR_STATUS_TAIL.unpack_from(
            body, offset + stride - CAR_STATUS_TAIL.size
        )
        visual_compound = prefix[14]
        self.tyre_compound = VISUAL_COMPOUND_NAMES.get(visual_compound, "unknown")
        self.tyre_age_laps = prefix[15]
        self.ers_mguk_power_w = prefix[18]
        if self.ers_mguk_power_w > 50_000.0:
            self.ers_mguk_saw_positive = True
        self.ers_store_pct = joules_to_percent(prefix[19])
        self.ers_deploy_mode_code = prefix[20]
        harvested_mguk_j = max(prefix[21], 0.0)
        if self.ers_harvested_mguk_j is not None:
            # Active MGU-K regeneration (> 500 J since previous CarStatus packet, ~10 kW at 20 Hz).
            self.ers_harvesting_now = (
                harvested_mguk_j - self.ers_harvested_mguk_j
            ) > 500.0
        else:
            self.ers_harvesting_now = False
        self.ers_harvested_mguk_j = harvested_mguk_j
        self.ers_harvested_mguk_mj = joules_to_mj(harvested_mguk_j)
        self.ers_harvested_mguh_mj = joules_to_mj(prefix[22])
        self.ers_harvested_mj = round(
            self.ers_harvested_mguk_mj + self.ers_harvested_mguh_mj, 2
        )
        self.ers_deployed_mj = joules_to_mj(deployed_j)
        if self.ers_harvested_mj > self.ers_peak_harvested_this_lap_mj:
            self.ers_peak_harvested_this_lap_mj = self.ers_harvested_mj
        if self.ers_deployed_mj > self.ers_peak_deployed_this_lap_mj:
            self.ers_peak_deployed_this_lap_mj = self.ers_deployed_mj
        if stride == 59:
            harvest_limit_j = struct.unpack_from(
                "<f", body, offset + CAR_STATUS_PREFIX.size
            )[0]
            self.ers_harvest_limit_mj = (
                joules_to_mj(harvest_limit_j) if harvest_limit_j > 0 else None
            )
        else:
            self.ers_harvest_limit_mj = None
        if self.ers_lap_start_pct is None:
            self.ers_lap_start_pct = self.ers_store_pct
        if (
            self.ers_min_store_this_lap_pct is None
            or self.ers_store_pct < self.ers_min_store_this_lap_pct
        ):
            self.ers_min_store_this_lap_pct = self.ers_store_pct
        self._race_dirty = True

    def read_lap(self, lap: tuple) -> None:
        (
            last_lap_ms,
            delta_front_ms,
            delta_front_min,
            distance,
            car_position,
            lap_number,
            pit_status,
            driver_status,
        ) = (
            lap[0],
            lap[6],
            lap[7],
            lap[10],
            lap[13],
            lap[14],
            lap[15],
            lap[25],
        )
        total_front_ms = delta_front_min * 60_000 + delta_front_ms
        new_delta = (
            round(total_front_ms / 1000.0, 2)
            if total_front_ms > 0 and car_position != 1
            else None
        )
        if new_delta != self.delta_to_car_ahead_s:
            self.delta_to_car_ahead_s = new_delta
            self._race_dirty = True
        if self.lap_number is None:
            self.start_lap()  # first packet of the session
        elif lap_number < self.lap_number:
            # Flashback to an earlier lap: drop any race laps and completed-lap ERS stats from here onwards.
            self.race_laps = [
                point for point in self.race_laps if point.lap_number < lap_number
            ]
            self.stint_turn_tables = [
                (num, turns)
                for num, turns in self.stint_turn_tables
                if num < lap_number
            ]
            self.stint_clean_wear_rates = [
                (num, rate)
                for num, rate in self.stint_clean_wear_rates
                if num < lap_number
            ]
            self.ers_lap_history = [
                point for point in self.ers_lap_history if point.lap_number < lap_number
            ]
            self.ers_clean_traces = [
                (num, trace) for num, trace in self.ers_clean_traces if num < lap_number
            ]
            self._reset_ers_last_lap()
            self.ers_avg_lap_trace = self._compute_avg_ers_trace()
            self.red_flag_active = False
            self.red_flag_stopped = False
            self.pending_restart_lap = False
            self.start_lap()
        elif lap_number > self.lap_number:
            self.finish_lap(last_lap_ms / 1000)
            self.start_lap()
        elif distance < self.lap_distance - 5:  # flashback inside the lap
            self.samples = [
                sample for sample in self.samples if sample["distance"] < distance
            ]
            if not self.samples:
                self.clear_live_view()
            if self.track_length > 0:
                cutoff_bucket = int(
                    min(max(distance / self.track_length, 0.0), 0.9999)
                    * ERS_TRACE_BUCKETS
                )
                self.ers_trace_buckets = {
                    idx: val
                    for idx, val in self.ers_trace_buckets.items()
                    if idx < cutoff_bucket
                }
            self.ers_clipping_now = False
            self.ers_clip_streak = 0
            self.ers_pending_clip_m = 0.0
            self.ers_pending_clip_buckets = set()
            self.last_ers_sample_distance = distance
            self._race_dirty = True
        if distance < 0 and self.is_race_session:
            # Cars starting on the grid sit behind the start/finish line (negative lap distance).
            self.lap_had_standing_start = True
        self.lap_number = lap_number
        self.lap_distance = distance
        self.lap_time = lap[1] / 1000
        self.on_track = not pit_status and driver_status in (
            1,
            4,
        )  # flying lap or on track
        if self.red_flag_active and not self.on_track:
            self.red_flag_stopped = True
        if self.on_track and not self.samples:
            early_tt_start = (
                self.mode == "tt"
                and self.track_length > 0
                and distance < 0.05 * self.track_length
            )
            if distance < 0 or early_tt_start:
                # Leaving the TT garage or spawning on a flying lap keeps the same lap_number,
                # so clear unusable/pit flags inherited before the timed lap actually starts.
                self.lap_is_usable = True
                self.lap_had_pit = False
        if pit_status:
            self.lap_had_pit = True
        if not self.on_track:
            self.lap_is_usable = False
            if self.mode == "tt":
                self.left_garage_pending_setup = True

    def finish_lap(self, lap_time: float) -> None:
        self.left_garage_pending_setup = False
        self.last_lap = round(lap_time, 3) if lap_time > 0 else None
        max_wear = round(max(self.wear), 1) if self.wear else None
        previous_wear = self.race_laps[-1].max_wear_percent if self.race_laps else None
        current_compound = (
            self.tyre_compound if self.tyre_compound != "unknown" else None
        )
        wear_dropped = (
            max_wear is not None
            and previous_wear is not None
            and max_wear + 5.0 < previous_wear
        )
        compound_changed = (
            current_compound is not None
            and self.stint_compound is not None
            and current_compound != self.stint_compound
        )
        stint_changed = wear_dropped or compound_changed
        # When pitting before the line, the completed in-lap belongs to the outgoing stint;
        # the next lap starts the new stint cleanly.
        if stint_changed and self.lap_had_pit:
            lap_stint = self.stint_number
            self.stint_number += 1
            self.stint_turn_tables = []
            self.stint_clean_wear_rates = []
        elif stint_changed:
            self.stint_number += 1
            lap_stint = self.stint_number
            self.stint_turn_tables = []
            self.stint_clean_wear_rates = []
        else:
            lap_stint = self.stint_number
        if current_compound is not None:
            self.stint_compound = current_compound

        started_from_grid = (
            bool(self.samples)
            and self.samples[0]["distance"] < 150
            and self.samples[0]["speed"] < 30
        )
        is_clean = not (
            self.lap_had_pit
            or self.lap_had_safety_car
            or self.lap_had_standing_start
            or started_from_grid
        )

        completed_lap_num = self.lap_number or (len(self.race_laps) + 1)

        # Only update completed-lap ERS stats from green-flag racing laps so VSC/SC/pit
        # laps never poison headroom, clipping, or harvest-rate advice on the restart.
        if is_clean:
            if self.ers_store_pct is not None and self.ers_lap_start_pct is not None:
                self.ers_net_last_lap_pct = round(
                    self.ers_store_pct - self.ers_lap_start_pct, 1
                )
            if self.ers_store_pct is not None:
                self.ers_harvested_last_lap_mj = round(
                    max(self.ers_peak_harvested_this_lap_mj, self.ers_harvested_mj), 2
                )
                self.ers_deployed_last_lap_mj = round(
                    max(self.ers_peak_deployed_this_lap_mj, self.ers_deployed_mj), 2
                )
            if self.ers_min_store_this_lap_pct is not None:
                self.ers_min_store_last_lap_pct = self.ers_min_store_this_lap_pct
            self.ers_clipping_distance_last_lap_m = round(
                self.ers_clipping_distance_this_lap_m
            )
            self.ers_hit_ceiling_last_lap = self.ers_hit_ceiling_this_lap
            if self.ers_trace_buckets:
                self.ers_last_lap_trace = self._serialize_ers_trace(
                    self.ers_trace_buckets
                )
                self.ers_clean_traces = [
                    (num, trace)
                    for num, trace in self.ers_clean_traces
                    if num != completed_lap_num
                ]
                self.ers_clean_traces.append(
                    (completed_lap_num, dict(self.ers_trace_buckets))
                )
                self.ers_avg_lap_trace = self._compute_avg_ers_trace()

        if self.is_race_session and lap_time > 0:
            if self.ers_store_pct is not None:
                self.ers_lap_history = [
                    point
                    for point in self.ers_lap_history
                    if point.lap_number != completed_lap_num
                ]
                self.ers_lap_history.append(
                    ErsLapPoint(
                        lap_number=completed_lap_num,
                        store_percent=round(self.ers_store_pct, 1),
                        hit_ceiling=self.ers_hit_ceiling_this_lap,
                        neutralized=bool(self.lap_had_safety_car),
                    )
                )
            self.race_laps = [
                point
                for point in self.race_laps
                if point.lap_number != completed_lap_num
            ]
            self.race_laps.append(
                RaceLapPoint(
                    lap_number=completed_lap_num,
                    time_s=round(lap_time, 3),
                    max_wear_percent=max_wear,
                    compound=current_compound,
                    is_clean=is_clean,
                    stint=lap_stint,
                )
            )
            if is_clean and self.wear_start and self.wear:
                wheel_deltas = [
                    end - start for start, end in zip(self.wear_start, self.wear)
                ]
                if min(wheel_deltas) >= 0 and max(wheel_deltas) > 0:
                    self.stint_clean_wear_rates = [
                        (num, rate)
                        for num, rate in self.stint_clean_wear_rates
                        if num != completed_lap_num
                    ]
                    self.stint_clean_wear_rates.append(
                        (completed_lap_num, round(max(wheel_deltas), 2))
                    )

        started_at_the_line = (
            self.samples and self.samples[0]["distance"] < 0.05 * self.track_length
        )
        recorded = False
        if self.lap_is_usable and started_at_the_line and lap_time > 0:
            self.laps.append(
                {
                    "time": round(lap_time, 3),
                    "samples": self.samples,
                    "wear_start": self.wear_start,
                    "wear_end": self.wear,
                    "lap_number": completed_lap_num,
                    "stint": lap_stint,
                    "is_clean": is_clean,
                    "max_wear_percent": max_wear,
                    "compound": (
                        self.tyre_compound if self.tyre_compound != "unknown" else None
                    ),
                }
            )
            self.summary = summarise_laps(list(self.laps))
            self.record_lap(self.laps[-1])
            recorded = True
        if (
            self.is_race_session
            and not recorded
            and is_clean
            and lap_time > 0
            and self.live.turns
        ):
            # Keep cumulative stint corner metrics even if a mid-lap hiccup skipped record_lap.
            self.stint_turn_tables = [
                (num, turns)
                for num, turns in self.stint_turn_tables
                if num != completed_lap_num
            ]
            self.stint_turn_tables.append((completed_lap_num, list(self.live.turns)))
            self._race_dirty = True

    def record_lap(self, lap: dict) -> None:
        """Add a complete lap to the session."""
        if self.session is None:
            return
        places = self.place_turns(self.effective_track_id())
        driven = resample_lap(lap["samples"], self.track_length)
        turns = measure_handling(driven, places) if places else []
        averaged_turns = average_laps([turns]) if turns else []
        if self.is_race_session and averaged_turns and lap.get("is_clean", True):
            lap_num = lap.get("lap_number", 0)
            self.stint_turn_tables = [
                (num, turns) for num, turns in self.stint_turn_tables if num != lap_num
            ]
            self.stint_turn_tables.append((lap_num, averaged_turns))
            self._race_dirty = True
        self.session.laps.append(
            LapRecord(
                version=self.version,
                time=lap["time"],
                lap_number=lap.get("lap_number", 0),
                stint=lap.get("stint", 1),
                is_clean=lap.get("is_clean", True),
                max_wear_percent=lap.get("max_wear_percent"),
                compound=lap.get("compound"),
                setup=self.setup,
                summary=summarise_laps([lap]),
                turns=averaged_turns,
                trace=make_trace(driven, self.track_length),
            )
        )

    def read_setup(self, setup: tuple) -> None:
        names = [
            "front_wing",
            "rear_wing",
            "diff_on_throttle",
            "diff_off_throttle",
            "front_camber",
            "rear_camber",
            "front_toe",
            "rear_toe",
            "front_suspension",
            "rear_suspension",
            "front_arb",
            "rear_arb",
            "front_ride_height",
            "rear_ride_height",
            "brake_pressure",
            "brake_bias",
            None,  # None: engine braking
            "rl_pressure",
            "rr_pressure",
            "fl_pressure",
            "fr_pressure",
        ]
        values = {
            name: snap_slider(name, value) for name, value in zip(names, setup) if name
        }
        if setup[14]:  # all zeros when the game has no setup to show
            previous_values = self.setup.model_dump() if self.setup is not None else None
            changed_sliders = (
                {
                    name
                    for name, value in values.items()
                    if previous_values[name] != value
                }
                if previous_values is not None
                else set()
            )
            setup_changed = bool(changed_sliders)
            self.setup = SetupSliders(**values)
            live_race_tweak = self.is_race_session and changed_sliders.issubset(
                RACE_LIVE_SLIDERS
            )
            if setup_changed and not live_race_tweak:  # laps driven with another setup would mislead
                self.laps.clear()
                self.summary = None
                early_on_straight = (
                    self.track_length > 0
                    and self.lap_distance < 0.05 * self.track_length
                )
                garage_delayed = self.left_garage_pending_setup
                self.left_garage_pending_setup = False
                # Packet 5 arrives at ~1-2 Hz, so after changing setup in the TT garage it
                # often lands well after the start/finish line of the new lap; keep that lap usable.
                if self.on_track and not early_on_straight and not garage_delayed:
                    self.samples = []
                    self.clear_live_view()
                    self.lap_is_usable = False

    def _update_ers_telemetry(
        self, speed: float, throttle: float, brake: float
    ) -> None:
        if (
            brake > 0.2 or (throttle < 0.1 and speed > 60)
        ) and self.ers_store_pct >= 99.0:
            self.ers_hit_ceiling_this_lap = True

        # 1. Super clipping (F1 26): MGU-K switches off deploy to harvest energy at full
        #    throttle (works at any speed including > 290 km/h, even with battery well above 0%).
        super_clip = self.ers_harvesting_now or (
            self.ers_mguk_power_w is not None and self.ers_mguk_power_w < -5_000.0
        )
        # 2. Early deploy cut / derating below 285 km/h (before the normal 290 km/h taper).
        mguk_cut_clip = (
            self.ers_mguk_saw_positive
            and speed < 285
            and self.ers_mguk_power_w is not None
            and self.ers_mguk_power_w <= 5_000.0
        )
        battery_empty_clip = self.ers_store_pct <= 2.5
        raw_clipping = (
            self.version == "f1_26"
            and throttle > 0.95
            and speed >= 180
            and self.ers_deploy_mode_code != 0
            and (super_clip or mguk_cut_clip or battery_empty_clip)
        )
        step_m = 0.0
        if self.last_ers_sample_distance is not None:
            delta_m = self.lap_distance - self.last_ers_sample_distance
            if 0 < delta_m < 100:
                step_m = delta_m

        bucket = (
            int(
                min(max(self.lap_distance / self.track_length, 0.0), 0.9999)
                * ERS_TRACE_BUCKETS
            )
            if self.track_length > 0
            else None
        )

        was_clipping = self.ers_clipping_now
        if raw_clipping:
            self.ers_clip_streak += 1
            threshold = 2 if battery_empty_clip else CLIP_MIN_TICKS
            if self.ers_clip_streak < threshold:
                self.ers_pending_clip_m += step_m
                if bucket is not None:
                    self.ers_pending_clip_buckets.add(bucket)
                confirmed_clip = False
            else:
                confirmed_clip = True
                self.ers_clipping_distance_this_lap_m += (
                    self.ers_pending_clip_m + step_m
                )
                self.ers_pending_clip_m = 0.0
                for pending_bucket in self.ers_pending_clip_buckets:
                    prev_b = self.ers_trace_buckets.get(pending_bucket)
                    if prev_b is not None:
                        self.ers_trace_buckets[pending_bucket] = (prev_b[0], True)
                self.ers_pending_clip_buckets.clear()
        else:
            self.ers_clip_streak = 0
            self.ers_pending_clip_m = 0.0
            self.ers_pending_clip_buckets.clear()
            confirmed_clip = False

        self.ers_clipping_now = confirmed_clip
        if confirmed_clip != was_clipping:
            self._race_dirty = True

        if bucket is not None:
            prev = self.ers_trace_buckets.get(bucket)
            next_val = (
                (self.ers_store_pct, confirmed_clip)
                if prev is None
                else (min(prev[0], self.ers_store_pct), prev[1] or confirmed_clip)
            )
            if next_val != prev:
                self.ers_trace_buckets[bucket] = next_val
                # Throttle dirty refreshes to new buckets, clip flips, or >=1.5% drops (~1-2 Hz max).
                if (
                    prev is None
                    or next_val[1] != prev[1]
                    or abs(prev[0] - next_val[0]) >= 1.5
                ):
                    self._race_dirty = True
        self.last_ers_sample_distance = self.lap_distance

    def read_telemetry(self, car: tuple) -> None:
        if self.red_flag_active and (not self.on_track or car[0] < 5):
            self.red_flag_stopped = True
        if not self.on_track or self.lap_distance < 0:
            if self.ers_clipping_now:
                self._race_dirty = True
            self.ers_clipping_now = False
            self.ers_clip_streak = 0
            self.ers_pending_clip_m = 0.0
            self.ers_pending_clip_buckets = set()
            return
        if (
            self.red_flag_active
            and self.red_flag_stopped
            and self.lap_distance > 50
            and car[0] > 40
        ):
            # Fallback if LGOT packet was missed after the car stopped for a Red Flag.
            self.red_flag_active = False
            self.red_flag_stopped = False
            self.lap_had_standing_start = True
            self.pending_restart_lap = False
            self._race_dirty = True
        neutralized = self.red_flag_active or self.safety_car_status in (1, 2, 3)
        if self.is_race_session and self.ers_store_pct is not None and not neutralized:
            self._update_ers_telemetry(car[0], car[1], car[3])

        if self.motion is None:
            return
        slip_ratios = [abs(value) for value in self.motion[16:20]]
        slip_angles = [abs(math.degrees(value)) for value in self.motion[20:24]]
        self.samples.append(
            {
                "distance": self.lap_distance,
                "time": self.lap_time,
                "speed": car[0],
                "throttle": car[1],
                "steer": car[2],
                "brake": car[3],
                "gear": car[5],
                "rear_ratio": max(slip_ratios[:2]),
                "front_ratio": max(slip_ratios[2:]),
                "rear_slip": sum(slip_angles[:2]) / 2,
                "front_slip": sum(slip_angles[2:]) / 2,
                "temperatures": car[18:22],
                "wear_max": max(self.wear) if self.wear else None,
            }
        )
        if abs(self.lap_distance - self.live_distance) >= LIVE_UPDATE_METRES:
            self.live_distance = self.lap_distance
            self.update_live_view()

    def update_live_view(self) -> None:
        samples = self.samples
        self.live = LapView(
            version=self.version,
            summary=summarise_laps(
                [
                    {
                        "samples": samples,
                        "time": None,
                        "wear_start": None,
                        "wear_end": None,
                    }
                ]
            ),
        )
        places = self.place_turns(self.effective_track_id())
        if not places:
            return
        distances = [sample["distance"] for sample in samples]

        def was_driven(place: float) -> bool:
            def has_sample(distance: float) -> bool:
                start = bisect.bisect_left(distances, distance - LARGEST_GAP_METRES)
                return (
                    start < len(distances)
                    and distances[start] <= distance + LARGEST_GAP_METRES
                )

            return all(
                has_sample(place + offset)
                for offset in (-SPEED_POINT_METRES, 0, SPEED_POINT_METRES)
            )

        rows = measure_handling(resample_lap(samples, self.track_length), places)
        self.live.turns = average_laps(
            [[row for row, (_, place) in zip(rows, places) if was_driven(place)]]
        )
        passed = [
            number
            for number, place in places
            if place + SPEED_POINT_METRES <= self.lap_distance
        ]
        self.latest_turn = passed[-1] if passed else self.latest_turn
        self._race_dirty = True

    def place_turns(self, track_id: str | None) -> list[tuple[str, float]]:
        """Return the number and the distance of every turn, in the metres of the game."""
        turns = load_turns().get(track_id, [])
        if not turns or not self.track_length:
            return []
        # The game may use a slightly different length for the same lap.
        scale = self.track_length / (self.tracks[track_id].length_km * 1000)
        return [(turn.turn, turn.distance_m * scale) for turn in turns]

    def measure_laps(self, track_id: str | None) -> LapTables | None:
        """Measure the last laps turn by turn. Before the first complete lap, use the turns driven so far."""
        laps, places = list(self.laps), self.place_turns(track_id)
        history = self.session.setup_history(self.setup) if self.session else []
        stint_deltas = self.session.stint_turn_deltas() if self.session else []
        if not places:
            return None
        if not laps:
            return (
                LapTables(
                    turns=self.live.turns,
                    segments=[],
                    history=history,
                    stint_deltas=stint_deltas,
                )
                if (self.live.turns or history)
                else None
            )
        driven = [resample_lap(lap["samples"], self.track_length) for lap in laps]
        return LapTables(
            turns=average_laps([measure_handling(lap, places) for lap in driven]),
            segments=average_laps([measure_segments(lap, places) for lap in driven]),
            comparison=(
                compare_with_fastest(
                    [lap.turns for lap in self.session.laps_with_last_setup()]
                )
                if self.session
                else []
            ),
            history=history,
            stint_deltas=stint_deltas,
        )

    @staticmethod
    def _serialize_ers_trace(
        buckets: dict[int, tuple[float, bool]],
    ) -> list[ErsTracePoint]:
        return [
            ErsTracePoint(
                progress=round(idx / max(ERS_TRACE_BUCKETS - 1, 1), 3),
                store_percent=round(store_pct, 1),
                clipping=clipped,
            )
            for idx, (store_pct, clipped) in sorted(buckets.items())
        ]

    def _compute_avg_ers_trace(self) -> list[ErsTracePoint]:
        if not self.ers_clean_traces:
            return []
        bucket_values: dict[int, list[tuple[float, bool]]] = {}
        for _, trace in self.ers_clean_traces:
            for idx, val in trace.items():
                bucket_values.setdefault(idx, []).append(val)
        averaged: dict[int, tuple[float, bool]] = {}
        for idx, vals in bucket_values.items():
            avg_store = statistics.fmean(store for store, _ in vals)
            clip_votes = sum(1 for _, clipped in vals if clipped)
            averaged[idx] = (avg_store, clip_votes * 2 >= len(vals))
        return self._serialize_ers_trace(averaged)

    def _build_tyre_summary(self) -> TyreSummary | None:
        if not self.wear:
            return None
        # Packet 10 wheel order is RL, RR, FL, FR -> convert to FL, FR, RL, RR.
        ordered_wear = [
            round(self.wear[2], 1),
            round(self.wear[3], 1),
            round(self.wear[0], 1),
            round(self.wear[1], 1),
        ]
        max_wear = max(ordered_wear)
        wear_rate: float | None = None
        if self.stint_clean_wear_rates:
            recent_rates = [rate for _, rate in self.stint_clean_wear_rates[-5:]]
            wear_rate = round(statistics.fmean(recent_rates), 2)
        else:
            clean_stint_wears = [
                (lap.lap_number, lap.max_wear_percent)
                for lap in self.race_laps
                if lap.stint == self.stint_number
                and lap.is_clean
                and lap.max_wear_percent is not None
            ]
            consecutive_rates = [
                curr_wear - prev_wear
                for (prev_lap, prev_wear), (curr_lap, curr_wear) in zip(
                    clean_stint_wears, clean_stint_wears[1:]
                )
                if curr_lap == prev_lap + 1 and curr_wear > prev_wear
            ]
            if consecutive_rates:
                wear_rate = round(statistics.fmean(consecutive_rates[-5:]), 2)
        return TyreSummary(
            compound=self.tyre_compound,
            age_laps=self.tyre_age_laps,
            max_wear_percent=max_wear,
            wear_per_wheel=ordered_wear,
            wear_per_lap_percent=wear_rate,
        )

    def build_race_state(self) -> RaceState | None:
        """Assemble the deterministic race hub state during actual Race / Sprint sessions."""
        if not self.is_race_session:
            return None
        if not self._race_dirty and self._race_cache is not None:
            return self._race_cache
        current_lap = self.lap_number or 0
        active_track_id = self.effective_track_id()
        track = self.tracks.get(active_track_id) if active_track_id else None
        mode_names = ERS_MODE_NAMES_26 if self.version == "f1_26" else ERS_MODE_NAMES_25
        deploy_mode = mode_names.get(self.ers_deploy_mode_code, "medium")
        neutralized = self.red_flag_active or self.safety_car_status in (1, 2, 3)
        live_ers_trace = (
            self._serialize_ers_trace(self.ers_trace_buckets)
            if self.ers_trace_buckets
            else []
        )
        ers = None
        if self.ers_store_pct is not None:
            if self.version == "f1_25":
                ers = compute_ers_advice_f1_25(
                    store_percent=self.ers_store_pct,
                    deploy_mode=deploy_mode,
                    harvested_mguk_mj=self.ers_harvested_mguk_mj,
                    harvested_mguh_mj=self.ers_harvested_mguh_mj,
                    deployed_mj=self.ers_deployed_mj,
                    net_last_lap_percent=self.ers_net_last_lap_pct,
                    current_lap=current_lap,
                    total_laps=self.total_laps,
                    track=track,
                    hit_ceiling_last_lap=self.ers_hit_ceiling_last_lap,
                    deployed_last_lap_mj=self.ers_deployed_last_lap_mj,
                    delta_to_car_ahead_s=self.delta_to_car_ahead_s,
                    neutralized=neutralized,
                    lap_history=self.ers_lap_history,
                )
            else:
                ers = compute_ers_advice_f1_26(
                    store_percent=self.ers_store_pct,
                    deploy_mode=deploy_mode,
                    harvested_mj=self.ers_harvested_mj,
                    deployed_mj=self.ers_deployed_mj,
                    current_lap=current_lap,
                    total_laps=self.total_laps,
                    track=track,
                    harvest_limit_mj=self.ers_harvest_limit_mj,
                    harvested_last_lap_mj=self.ers_harvested_last_lap_mj,
                    deployed_last_lap_mj=self.ers_deployed_last_lap_mj,
                    min_store_last_lap_percent=self.ers_min_store_last_lap_pct,
                    net_last_lap_percent=self.ers_net_last_lap_pct,
                    clipping_distance_last_lap_m=self.ers_clipping_distance_last_lap_m,
                    clipping_now=self.ers_clipping_now,
                    hit_ceiling_last_lap=self.ers_hit_ceiling_last_lap,
                    delta_to_car_ahead_s=self.delta_to_car_ahead_s,
                    neutralized=neutralized,
                    last_lap_trace=self.ers_last_lap_trace,
                    avg_lap_trace=self.ers_avg_lap_trace,
                    live_trace=live_ers_trace,
                )

        current_lap_clean = not (
            neutralized
            or self.lap_had_pit
            or self.lap_had_safety_car
            or self.lap_had_standing_start
        )
        turn_tables = [turns for _, turns in self.stint_turn_tables]
        if current_lap_clean and self.live.turns:
            turn_tables.append(self.live.turns)
        safety_car_state = (
            "red_flag"
            if self.red_flag_active
            else SAFETY_CAR_NAMES.get(self.safety_car_status, "none")
        )
        state = RaceState(
            current_lap=current_lap,
            total_laps=self.total_laps,
            safety_car=safety_car_state,
            weather_now=WEATHER_NAMES.get(self.weather_code, "clear"),
            rain_forecast=self.weather_forecast,
            ers=ers,
            tyres=self._build_tyre_summary(),
            lap_history=list(self.race_laps),
            turn_metrics=compute_race_turn_metrics(turn_tables),
        )
        self._race_cache = state
        self._race_dirty = False
        return state

    def get_state(self, receiving: bool) -> TelemetryState:
        progress = None
        if self.track_length and self.lap_number is not None:
            progress = min(max(self.lap_distance / self.track_length, 0), 1)
        return TelemetryState(
            listening=self.listening,
            receiving=receiving,
            version=self.version,
            track_id=self.track_id,
            track_length=self.track_length,
            mode=self.mode,
            weather=self.weather,
            lap_progress=progress,
            setup=self.setup,
            lap_time=self.lap_time,
            last_lap=self.last_lap,
            live=self.live,
            latest_turn=self.latest_turn,
            session_laps=len(self.session.laps) if self.session else 0,
            team_key=self.team_key,
            team_color=self.team_color,
            race=self.build_race_state(),
        )


class UdpProtocol(asyncio.DatagramProtocol):
    def __init__(self, reader: TelemetryReader):
        self.reader = reader

    def datagram_received(self, data: bytes, address: tuple) -> None:
        self.reader.read_packet(data)


async def start_listening(
    reader: TelemetryReader, port: int = UDP_PORT
) -> asyncio.DatagramTransport | None:
    """Open the UDP port. Returns None when another program is using it."""
    receiver = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    receiver.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, RECEIVE_BUFFER_BYTES)
    receiver.setblocking(False)
    try:
        receiver.bind((UDP_HOST, port))
    except OSError:
        receiver.close()
        return None
    transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
        lambda: UdpProtocol(reader), sock=receiver
    )
    reader.listening = True
    return transport
