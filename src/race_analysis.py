"""Pure deterministic race calculations: ERS budget, weather forecast, and per-turn race load.

No UDP or AI dependencies live here, so every calculation is fast and unit-tested directly.
"""

import statistics
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from src.ers_f1_25 import ERS_MAX_JOULES, ErsAdviceF125
from src.ers_f1_26 import ErsAdviceF126

RECENT_TURN_WINDOW_LAPS = 3
MAX_FORECAST_STEPS = 6

WEATHER_NAMES: dict[int, str] = {
    0: "clear",
    1: "light_cloud",
    2: "overcast",
    3: "light_rain",
    4: "heavy_rain",
    5: "storm",
}

SAFETY_CAR_NAMES: dict[int, Literal["none", "sc", "vsc", "formation", "red_flag"]] = {
    0: "none",
    1: "sc",
    2: "vsc",
    3: "formation",
}

ErsAdvice = Annotated[ErsAdviceF125 | ErsAdviceF126, Field(discriminator="version")]

VISUAL_COMPOUND_NAMES: dict[int, str] = {
    16: "soft",
    17: "medium",
    18: "hard",
    7: "inter",
    8: "wet",
    15: "wet",
    19: "super_soft",
    20: "soft",
    21: "medium",
    22: "hard",
}


class WeatherStep(BaseModel):
    time_offset_min: int
    weather: str
    rain_percent: int
    track_temp_c: int | None = None


class TyreSummary(BaseModel):
    compound: str
    age_laps: int
    max_wear_percent: float
    wear_per_wheel: list[float]  # FL, FR, RL, RR
    wear_per_lap_percent: float | None = None


class RaceLapPoint(BaseModel):
    lap_number: int
    time_s: float
    max_wear_percent: float | None = None
    compound: str | None = None
    is_clean: bool = True
    stint: int = 1


class RaceTurnMetric(BaseModel):
    turn: str
    time_loss_s: float | None = None
    wear_delta_percent: float | None = None
    apex_speed_kmh: int | None = None


class RaceState(BaseModel):
    current_lap: int
    total_laps: int
    safety_car: Literal["none", "sc", "vsc", "formation", "red_flag"] = "none"
    weather_now: str = "clear"
    rain_forecast: list[WeatherStep] = []
    ers: ErsAdvice | None = None
    tyres: TyreSummary | None = None
    lap_history: list[RaceLapPoint] = []
    turn_metrics: list[RaceTurnMetric] = []


def joules_to_percent(joules: float) -> float:
    clamped = min(max(joules, 0.0), ERS_MAX_JOULES)
    return round((clamped / ERS_MAX_JOULES) * 100.0, 1)


def joules_to_mj(joules: float) -> float:
    return round(max(joules, 0.0) / 1_000_000.0, 2)


def summarize_weather_forecast(steps: list[WeatherStep]) -> list[WeatherStep]:
    """Keep unique upcoming weather forecast steps sorted by time offset."""
    by_offset: dict[int, WeatherStep] = {}
    for step in steps:
        if step.time_offset_min not in by_offset:
            by_offset[step.time_offset_min] = step
    ordered = sorted(by_offset.values(), key=lambda step: step.time_offset_min)
    return ordered[:MAX_FORECAST_STEPS]


def compute_race_turn_metrics(
    stint_turn_tables: list[list[dict]],
) -> list[RaceTurnMetric]:
    """Compute per-turn pace loss (vs best pass in stint) and mean tyre wear delta."""
    if not stint_turn_tables:
        return []
    by_turn: dict[str, list[dict]] = {}
    for table in stint_turn_tables:
        for row in table:
            turn_name = row.get("turn")
            if turn_name is not None:
                by_turn.setdefault(turn_name, []).append(row)

    metrics: list[RaceTurnMetric] = []
    for turn_name, passes in by_turn.items():
        times = [
            row["time_through_s"]
            for row in passes
            if row.get("time_through_s") is not None
        ]
        recent_times = times[-RECENT_TURN_WINDOW_LAPS:]
        time_loss: float | None = None
        if len(times) >= 2 and recent_times:
            best_time = min(times)
            time_loss = round(max(0.0, statistics.fmean(recent_times) - best_time), 3)

        wear_deltas = [
            row["tyre_wear_delta"]
            for row in passes
            if row.get("tyre_wear_delta") is not None and row["tyre_wear_delta"] >= 0
        ]
        wear_delta = round(statistics.fmean(wear_deltas), 3) if wear_deltas else None

        speeds = [
            row["apex_speed_kmh"]
            for row in passes[-RECENT_TURN_WINDOW_LAPS:]
            if row.get("apex_speed_kmh") is not None
        ]
        apex_speed = round(statistics.fmean(speeds)) if speeds else None

        metrics.append(
            RaceTurnMetric(
                turn=turn_name,
                time_loss_s=time_loss,
                wear_delta_percent=wear_delta,
                apex_speed_kmh=apex_speed,
            )
        )
    return metrics
