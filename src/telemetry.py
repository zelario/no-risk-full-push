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

from src.data_loader import load_turns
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
    GameVersion,
    Mode,
    SetupSliders,
    TrackProfile,
    Weather,
    snap_slider,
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
LAP_DATA = struct.Struct("<IIHBHBHBHBfffBBBBBBBBBBBBBBBHHBfB")
CAR_SETUP = struct.Struct("<BBBBffffBBBBBBBBBffffBf")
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

PACKET_SESSION, PACKET_LAP, PACKET_SETUPS = 1, 2, 5
PACKET_TELEMETRY, PACKET_DAMAGE, PACKET_MOTION_EX = 6, 10, 13

TIME_TRIAL_SESSION = 18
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
LENGTH_TOLERANCE = (
    0.01  # a bigger difference means that a mod replaced the official track
)
AMBIGUOUS_LENGTH_GAP = (
    0.003  # two mods closer than this cannot be told apart by length alone
)
LOOSE_LENGTH_TOLERANCE = 0.03  # still the official track when no mod fits better

LAPS_IN_SUMMARY = 3
LIVE_UPDATE_METRES = 50  # how often the live view is measured again
LARGEST_GAP_METRES = (
    25  # with a bigger hole in the samples, that part of the track was not driven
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


def identify_track(
    game_track_id: int, length_metres: int, tracks: dict[str, TrackProfile]
) -> str | None:
    """Return our track id. Mods reuse the id of the track they replace, so the length decides.

    None means a mod track that the app does not know.
    """

    def length_error(track: TrackProfile) -> float:
        return abs(track.length_km * 1000 - length_metres) / length_metres

    if not length_metres:
        return None
    official = GAME_TRACKS.get(game_track_id)
    if official and length_error(tracks[official]) <= LENGTH_TOLERANCE:
        return official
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

    def __init__(self, tracks: dict[str, TrackProfile]):
        self.tracks = tracks
        self.session = None
        self.listening = False
        self.packet_count = 0
        self.session_uid = None
        self.selected_track_id: str | None = None
        self.reset()

    def set_selected_track(self, track_id: str | None) -> None:
        """Remember the track chosen in the UI as fallback when UDP cannot identify a mod."""
        self.selected_track_id = track_id
        if self.track_id is None and self.samples and self.track_length:
            self.update_live_view()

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
        self.track_length = 0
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
        self.start_lap()

    def clear_live_view(self) -> None:
        self.live = LapView()
        self.latest_turn = None
        self.live_distance = 0.0

    def start_lap(self) -> None:
        self.samples = []
        self.clear_live_view()
        self.wear_start = self.wear
        self.lap_is_usable = True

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
            elif packet_id == PACKET_SETUPS:
                self.read_setup(CAR_SETUP.unpack_from(body, player * CAR_SETUP.size))
            elif packet_id == PACKET_TELEMETRY:
                self.read_telemetry(
                    CAR_TELEMETRY_START.unpack_from(
                        body, player * CAR_TELEMETRY_SIZE[packet_format]
                    )
                )
            elif packet_id == PACKET_DAMAGE:
                self.wear = CAR_DAMAGE_WEAR.unpack_from(body, player * CAR_DAMAGE_SIZE)
                self.wear_start = self.wear_start or self.wear
            elif packet_id == PACKET_MOTION_EX:
                self.motion = MOTION_EX.unpack_from(body)
        except (
            struct.error,
            ValueError,
        ):  # too short, or with values that are not numbers
            return

    def read_session(self, body: memoryview) -> None:
        weather, _, _, _, length, session_type, game_track_id, formula = (
            SESSION_START.unpack_from(body)
        )
        self.track_length = length
        self.track_id = identify_track(game_track_id, length, self.tracks)
        self.version = "f1_26" if formula == FORMULA_2026 else "f1_25"
        self.mode = "tt" if session_type == TIME_TRIAL_SESSION else "race"
        self.weather = "wet" if weather >= FIRST_WET_WEATHER else "dry"
        session = Session(
            version=self.version, track_id=self.track_id, session_type=session_type
        )
        if (
            self.session is None
            or self.session.model_copy(update={"laps": []}) != session
        ):
            self.session = session

    def read_lap(self, lap: tuple) -> None:
        last_lap_ms, distance, lap_number, pit_status, driver_status = (
            lap[0],
            lap[10],
            lap[14],
            lap[15],
            lap[25],
        )
        if self.lap_number is None or lap_number < self.lap_number:
            self.start_lap()  # first packet, or a flashback to the previous lap
        elif lap_number > self.lap_number:
            self.finish_lap(last_lap_ms / 1000)
            self.start_lap()
        elif distance < self.lap_distance - 5:  # flashback inside the lap
            self.samples = [
                sample for sample in self.samples if sample["distance"] < distance
            ]
        self.lap_number = lap_number
        self.lap_distance = distance
        self.lap_time = lap[1] / 1000
        self.on_track = not pit_status and driver_status in (
            1,
            4,
        )  # flying lap or on track
        if not self.on_track:
            self.lap_is_usable = False

    def finish_lap(self, lap_time: float) -> None:
        self.last_lap = round(lap_time, 3) if lap_time > 0 else None
        started_at_the_line = (
            self.samples and self.samples[0]["distance"] < 0.05 * self.track_length
        )
        if self.lap_is_usable and started_at_the_line and lap_time > 0:
            self.laps.append(
                {
                    "time": round(lap_time, 3),
                    "samples": self.samples,
                    "wear_start": self.wear_start,
                    "wear_end": self.wear,
                }
            )
            self.summary = summarise_laps(list(self.laps))
            self.record_lap(self.laps[-1])

    def record_lap(self, lap: dict) -> None:
        """Add a complete lap to the session."""
        if self.session is None:
            return
        places = self.place_turns(self.effective_track_id())
        driven = resample_lap(lap["samples"], self.track_length)
        turns = measure_handling(driven, places) if places else []
        self.session.laps.append(
            LapRecord(
                version=self.version,
                time=lap["time"],
                setup=self.setup,
                summary=summarise_laps([lap]),
                turns=average_laps([turns]) if turns else [],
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
            setup_changed = self.setup is not None and self.setup.model_dump() != values
            self.setup = SetupSliders(**values)
            if setup_changed:  # laps driven with another setup would mislead
                self.laps.clear()
                self.summary = None
                self.samples = []
                self.clear_live_view()
                self.lap_is_usable = False

    def read_telemetry(self, car: tuple) -> None:
        if self.motion is None or not self.on_track or self.lap_distance < 0:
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
        if not places:
            return None
        if not laps:
            return (
                LapTables(turns=self.live.turns, segments=[], history=history)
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
        )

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
