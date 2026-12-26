"""Deterministic ERS strategy for EA Sports F1 26 cars.

F1 26 hybrid rules:
- 4.0 MJ battery store with a 350 kW MGU-K and no MGU-H.
- Single-lap cycling up to ~8.5 MJ/lap (lowered by the FIA on some tracks).
- Normal electrical deployment tapers down above ~290 km/h unless Overtake Mode
  is unlocked by being within 1.0 s of the car ahead.
- Manual Boost Mode dumps electrical power anywhere on track.

Strategy focuses on completed-lap energy cycles, real straight-line clipping /
super clipping detection, ceiling waste under braking, and Overtake Mode windows.
"""

from typing import Literal

from pydantic import BaseModel

from src.models import ErsTracePoint, TrackProfile

ATTACK_WINDOW_SECONDS = 1.0

TrackEnergyProfile = Literal["energy_rich", "balanced", "energy_starved"]

ERS_MODE_NAMES_26: dict[int, str] = {
    0: "none",
    1: "medium",
    2: "hotlap",
    3: "boost",
}

# (clipping_alert_metres, headroom_min_store_percent, overtake_min_store_percent)
TRACK_TARGETS_26: dict[TrackEnergyProfile, tuple[int, float, float]] = {
    "energy_rich": (120, 25.0, 20.0),
    "balanced": (100, 30.0, 25.0),
    "energy_starved": (60, 38.0, 35.0),
}


class ErsAdviceF126(BaseModel):
    version: Literal["f1_26"] = "f1_26"
    track_profile: TrackEnergyProfile
    store_percent: float
    deploy_mode: str
    harvested_mj: float
    deployed_mj: float
    harvested_last_lap_mj: float | None = None
    deployed_last_lap_mj: float | None = None
    harvest_limit_mj: float | None = None
    min_store_last_lap_percent: float | None = None
    net_last_lap_percent: float | None = None
    clipping_distance_last_lap_m: int = 0
    clipping_now: bool = False
    clipping_risk: bool = False
    hit_ceiling_last_lap: bool = False
    delta_to_car_ahead_s: float | None = None
    in_attack_window: bool = False
    last_lap_trace: list[ErsTracePoint] = []
    avg_lap_trace: list[ErsTracePoint] = []
    live_trace: list[ErsTracePoint] = []
    action: Literal["save", "balanced", "push"]


def classify_track_energy_f1_26(
    track: TrackProfile | None,
    harvest_limit_mj: float | None = None,
) -> TrackEnergyProfile:
    """Classify circuit energy balance under F1 26 rules (no MGU-H; straights are pure drain)."""
    if track is not None:
        attrs = track.attributes
        braking = attrs.get("braking_severity", 5.0)
        slow_corners = attrs.get("slow_corners", 3.0)
        straights = attrs.get("straight_ratio", 5.0)
        fast_corners = attrs.get("high_speed_corners", 3.0)

        supply = 0.60 * braking + 0.35 * slow_corners
        demand = 0.60 * straights + 0.45 * fast_corners
        score = supply - demand
        if score >= 0.5:
            return "energy_rich"
        if score <= -2.0:
            return "energy_starved"
        return "balanced"

    if harvest_limit_mj is not None and harvest_limit_mj > 1.0:
        if harvest_limit_mj <= 7.6:
            return "energy_starved"
        if harvest_limit_mj >= 8.3:
            return "energy_rich"
    return "balanced"


def _choose_action_f1_26(
    *,
    store_percent: float,
    min_store_last_lap_percent: float | None,
    net_last_lap_percent: float | None,
    headroom_min_store: float,
    overtake_min_store: float,
    laps_left: int | None,
    clipping_now: bool,
    clipped_last_lap: bool,
    hit_ceiling_last_lap: bool,
    in_attack_window: bool,
    neutralized: bool,
) -> Literal["save", "balanced", "push"]:
    if neutralized:
        return "save" if store_percent < 85.0 else "balanced"
    if clipping_now:
        return "save"
    if laps_left == 0:
        return "push" if store_percent >= 15.0 else "balanced"
    if clipped_last_lap:
        return "save"
    if (
        net_last_lap_percent is not None
        and net_last_lap_percent <= -12.0
        and store_percent < 45.0
    ):
        return "save"
    if in_attack_window:
        return "push" if store_percent >= overtake_min_store else "save"
    if hit_ceiling_last_lap:
        return "push"
    if (
        min_store_last_lap_percent is not None
        and min_store_last_lap_percent >= headroom_min_store
        and (net_last_lap_percent is None or net_last_lap_percent >= -3.0)
    ):
        return "push"
    return "balanced"


def compute_ers_advice_f1_26(
    store_percent: float,
    deploy_mode: str,
    harvested_mj: float,
    deployed_mj: float,
    current_lap: int,
    total_laps: int,
    track: TrackProfile | None = None,
    harvest_limit_mj: float | None = None,
    harvested_last_lap_mj: float | None = None,
    deployed_last_lap_mj: float | None = None,
    min_store_last_lap_percent: float | None = None,
    net_last_lap_percent: float | None = None,
    clipping_distance_last_lap_m: int = 0,
    clipping_now: bool = False,
    hit_ceiling_last_lap: bool = False,
    delta_to_car_ahead_s: float | None = None,
    neutralized: bool = False,
    last_lap_trace: list[ErsTracePoint] | None = None,
    avg_lap_trace: list[ErsTracePoint] | None = None,
    live_trace: list[ErsTracePoint] | None = None,
) -> ErsAdviceF126:
    """Compute F1 26 ERS guidance from completed-lap cycling and real straight-line clipping."""
    profile = classify_track_energy_f1_26(track, harvest_limit_mj)
    clip_alert_m, headroom_min_store, overtake_min_store = TRACK_TARGETS_26[profile]

    clean_limit = (
        round(harvest_limit_mj, 2)
        if harvest_limit_mj is not None and harvest_limit_mj > 0
        else None
    )
    laps_left = max(total_laps - current_lap, 0) if total_laps > 0 else None
    clipped_last_lap = clipping_distance_last_lap_m >= clip_alert_m
    clipping_risk = False if neutralized else (clipping_now or clipped_last_lap)
    in_attack_window = (
        not neutralized
        and delta_to_car_ahead_s is not None
        and 0.0 < delta_to_car_ahead_s <= ATTACK_WINDOW_SECONDS
    )

    action = _choose_action_f1_26(
        store_percent=store_percent,
        min_store_last_lap_percent=min_store_last_lap_percent,
        net_last_lap_percent=net_last_lap_percent,
        headroom_min_store=headroom_min_store,
        overtake_min_store=overtake_min_store,
        laps_left=laps_left,
        clipping_now=clipping_now,
        clipped_last_lap=clipped_last_lap,
        hit_ceiling_last_lap=hit_ceiling_last_lap,
        in_attack_window=in_attack_window,
        neutralized=neutralized,
    )
    return ErsAdviceF126(
        track_profile=profile,
        store_percent=round(store_percent, 1),
        deploy_mode=deploy_mode,
        harvested_mj=round(max(harvested_mj, 0.0), 2),
        deployed_mj=round(max(deployed_mj, 0.0), 2),
        harvested_last_lap_mj=(
            round(max(harvested_last_lap_mj, 0.0), 2)
            if harvested_last_lap_mj is not None
            else None
        ),
        deployed_last_lap_mj=(
            round(max(deployed_last_lap_mj, 0.0), 2)
            if deployed_last_lap_mj is not None
            else None
        ),
        harvest_limit_mj=clean_limit,
        min_store_last_lap_percent=(
            round(min_store_last_lap_percent, 1)
            if min_store_last_lap_percent is not None
            else None
        ),
        net_last_lap_percent=(
            round(net_last_lap_percent, 1) if net_last_lap_percent is not None else None
        ),
        clipping_distance_last_lap_m=max(0, int(clipping_distance_last_lap_m)),
        clipping_now=False if neutralized else clipping_now,
        clipping_risk=clipping_risk,
        hit_ceiling_last_lap=hit_ceiling_last_lap,
        delta_to_car_ahead_s=(
            round(delta_to_car_ahead_s, 2) if delta_to_car_ahead_s is not None else None
        ),
        in_attack_window=in_attack_window,
        last_lap_trace=list(last_lap_trace) if last_lap_trace else [],
        avg_lap_trace=list(avg_lap_trace) if avg_lap_trace else [],
        live_trace=list(live_trace) if live_trace else [],
        action=action,
    )
