"""Data shapes and slider limits shared by the whole backend."""

from typing import Literal

from pydantic import BaseModel, model_validator

GameVersion = Literal["f1_25", "f1_26"]
Mode = Literal["race", "tt"]
Weather = Literal["dry", "wet"]

TRACK_ATTRIBUTES = [
    "straight_ratio",
    "slow_corners",
    "medium_corners",
    "high_speed_corners",
    "braking_severity",
    "traction_demand",
    "kerb_usage",
    "surface_bumpiness",
    "tyre_wear_lateral",
    "elevation_change",
]

# slider -> (minimum, maximum, step).
# The limits come from the F1Laps "meta" pages, where they were the same on every track checked
# and in both game versions. The steps are the finest ones used by the collected setups.
SLIDERS = {
    "front_wing": (0, 50, 1),
    "rear_wing": (0, 50, 1),
    "diff_on_throttle": (10, 100, 5),
    "diff_off_throttle": (10, 100, 5),
    "front_camber": (-3.5, -2.5, 0.1),
    "rear_camber": (-2.2, -0.7, 0.1),
    "front_toe": (0, 0.5, 0.01),
    "rear_toe": (0, 0.5, 0.01),
    "front_suspension": (1, 41, 1),
    "rear_suspension": (1, 41, 1),
    "front_arb": (1, 21, 1),
    "rear_arb": (1, 21, 1),
    "front_ride_height": (10, 40, 1),
    "rear_ride_height": (40, 100, 1),
    "brake_pressure": (80, 100, 1),
    "brake_bias": (50, 70, 1),
    "fl_pressure": (22.5, 29.5, 0.1),
    "fr_pressure": (22.5, 29.5, 0.1),
    "rl_pressure": (20.5, 26.5, 0.1),
    "rr_pressure": (20.5, 26.5, 0.1),
}


# How many steps a (small, medium, large) change moves each slider. Taken from how much the collected
# setups of the same track, session and weather differ when they do: medium is close to the lower
# quartile, large to the median and small to half of medium. Tyre pressures are more careful, because
# fast drivers jump between extremes there. To be tuned by feel.
CHANGE_STEPS = {
    "front_wing": (2, 4, 7),
    "rear_wing": (2, 4, 7),
    "diff_on_throttle": (1, 3, 5),
    "diff_off_throttle": (1, 2, 3),
    "front_camber": (1, 1, 2),
    "rear_camber": (1, 1, 2),
    "front_toe": (1, 2, 3),
    "rear_toe": (1, 2, 3),
    "front_suspension": (1, 2, 4),
    "rear_suspension": (2, 4, 9),
    "front_arb": (2, 3, 7),
    "rear_arb": (2, 3, 7),
    "front_ride_height": (1, 1, 2),
    "rear_ride_height": (1, 2, 4),
    "brake_pressure": (1, 2, 3),
    "brake_bias": (1, 1, 2),
    "fl_pressure": (2, 5, 10),
    "fr_pressure": (2, 5, 10),
    "rl_pressure": (2, 5, 10),
    "rr_pressure": (2, 5, 10),
}
CHANGE_SIZES = ("small", "medium", "large")


def move_slider(slider: str, value: float, direction: int, size: str) -> float:
    """Return the value after a change. direction is 1 for a higher number and -1 for a lower one."""
    steps = CHANGE_STEPS[slider][CHANGE_SIZES.index(size)]
    return snap_slider(slider, value + direction * steps * SLIDERS[slider][2])


def snap_slider(slider: str, value: float) -> float:
    """Return the closest value the game accepts for this slider."""
    minimum, maximum, step = SLIDERS[slider]
    snapped = minimum + round((value - minimum) / step) * step
    return round(min(max(snapped, minimum), maximum), 2)


class SetupSliders(BaseModel):
    front_wing: float
    rear_wing: float
    diff_on_throttle: float
    diff_off_throttle: float
    front_camber: float
    rear_camber: float
    front_toe: float
    rear_toe: float
    front_suspension: float
    rear_suspension: float
    front_arb: float
    rear_arb: float
    front_ride_height: float
    rear_ride_height: float
    brake_pressure: float
    brake_bias: float
    fl_pressure: float
    fr_pressure: float
    rl_pressure: float
    rr_pressure: float

    @model_validator(mode="after")
    def check_limits(self):
        for slider, (minimum, maximum, _) in SLIDERS.items():
            value = getattr(self, slider)
            if not minimum <= value <= maximum:
                raise ValueError(f"{slider}={value} is outside {minimum} to {maximum}")
        return self


class SavedSetup(BaseModel):
    setup_id: str
    name: str
    version: GameVersion
    track_id: str
    sliders: SetupSliders


class CarSetup(SetupSliders):
    setup_id: str
    track_id: str
    mode: Mode
    weather: Weather
    lap_time_sec: float | None  # None when the source has no lap time
    lap_time_display: str
    source_name: str
    source_url: str
    notes: str


class TrackTurn(BaseModel):
    """One row of data/tracks/<track_id>/turns.csv: the shape of a corner, never how a lap was driven."""

    turn: str  # official number
    distance_m: int  # from the finish line
    type: Literal["slow", "medium", "fast"]  # from the radius
    direction: Literal["left", "right"]
    radius_m: int  # at the tightest point
    angle_degrees: int  # how much the track turns
    length_m: int
    slope_percent: float  # positive = uphill


class TrackSegment(BaseModel):
    """One row of data/tracks/<track_id>/segments.csv: the stretch of track between two turns."""

    segment: str  # "14-15" goes from turn 14 to turn 15
    start_m: int
    length_m: int
    straight_m: int  # longest straight part
    elevation_change_m: float
    slope_percent: float


class TrackProfile(BaseModel):
    track_id: str
    name: str
    country: str
    is_mod: bool
    length_km: float
    corners: int
    reference_tracks: list[
        str
    ]  # similar official tracks, chosen in advance for mod tracks
    attributes: dict[str, float]
    # Tracks added with "Other" are estimated by the agent and saved in my_tracks.json.
    is_custom: bool = False
    description: str = ""


class SimilarTrack(BaseModel):
    track_id: str
    name: str
    similarity: float  # 1 = identical, close to 0 = nothing in common
    attribute_differences: dict[str, float]  # donor minus target


class ErsTracePoint(BaseModel):
    progress: float  # 0.0 to 1.0 around the lap
    store_percent: float  # 0.0 to 100.0
    clipping: bool = False


class ErsLapPoint(BaseModel):
    lap_number: int
    store_percent: float  # 0.0 to 100.0 at lap end
    hit_ceiling: bool = False
    neutralized: bool = False


class InterpolationBaseline(BaseModel):
    version: GameVersion
    track_id: str
    mode: Mode
    weather: Weather
    sliders: SetupSliders
    donor_tracks: list[SimilarTrack]
    donor_setup_ids: list[str]
    notices: list[Literal["other_modes", "reference_tracks"]]
