"""Deterministic ERS strategy for EA Sports F1 25 cars.

F1 25 hybrid rules:
- 4.0 MJ battery store.
- 120 kW MGU-K with a 2.0 MJ/lap kinetic harvest cap under braking.
- Unlimited MGU-H thermal harvest at high throttle on straights.
- 4.0 MJ/lap deploy cap; modes are none, medium, hotlap, and overtake.

Strategy centers on holding a track-adapted tactical reserve for attack and defence,
spending surplus before hitting the 100% ceiling under braking, and draining the
reserve over the closing laps.
"""

from typing import Literal

from pydantic import BaseModel

from src.models import ErsLapPoint, TrackProfile

ERS_MAX_JOULES = 4_000_000.0
DEPLOY_CAP_WARNING_MJ = 3.85
ATTACK_WINDOW_SECONDS = 1.0

TrackEnergyProfile = Literal["energy_rich", "balanced", "energy_starved"]

ERS_MODE_NAMES_25: dict[int, str] = {
    0: "none",
    1: "medium",
    2: "hotlap",
    3: "overtake",
}

# (tactical_reserve_percent, surplus_push_percent, fast_drain_limit_percent)
TRACK_TARGETS_25: dict[TrackEnergyProfile, tuple[float, float, float]] = {
    "energy_rich": (25.0, 78.0, -18.0),
    "balanced": (35.0, 84.0, -16.0),
    "energy_starved": (45.0, 90.0, -12.0),
}


class ErsAdviceF125(BaseModel):
    version: Literal["f1_25"] = "f1_25"
    track_profile: TrackEnergyProfile
    store_percent: float
    deploy_mode: str
    harvested_mguk_mj: float
    harvested_mguh_mj: float
    harvested_mj: float
    deployed_mj: float
    net_last_lap_percent: float | None = None
    target_reserve_percent: float
    hit_ceiling_last_lap: bool = False
    deploy_cap_hit_last_lap: bool = False
    delta_to_car_ahead_s: float | None = None
    in_attack_window: bool = False
    lap_history: list[ErsLapPoint] = []
    action: Literal["save", "balanced", "push"]


def classify_track_energy_f1_25(track: TrackProfile | None) -> TrackEnergyProfile:
    """Classify circuit energy balance under F1 25 rules (with MGU-H straight harvest)."""
    if track is None:
        return "balanced"
    attrs = track.attributes
    braking = attrs.get("braking_severity", 5.0)
    slow_corners = attrs.get("slow_corners", 3.0)
    straights = attrs.get("straight_ratio", 5.0)
    fast_corners = attrs.get("high_speed_corners", 3.0)

    supply = 0.55 * braking + 0.35 * slow_corners + 0.20 * straights
    demand = 0.35 * straights + 0.65 * fast_corners
    score = supply - demand
    if score >= 1.5:
        return "energy_rich"
    if score <= -1.2:
        return "energy_starved"
    return "balanced"


def _choose_action_f1_25(
    *,
    store_percent: float,
    target_reserve: float,
    surplus_threshold: float,
    fast_drain_limit: float,
    net_last_lap_percent: float | None,
    laps_left: int | None,
    hit_ceiling_last_lap: bool,
    deploy_cap_hit: bool,
    in_attack_window: bool,
    neutralized: bool,
) -> Literal["save", "balanced", "push"]:
    if neutralized:
        return "save" if store_percent < 85.0 else "balanced"
    if laps_left == 0:
        return "push" if store_percent >= 12.0 else "balanced"
    if laps_left is not None and laps_left <= 3:
        if store_percent >= target_reserve + 10.0:
            return "push"
        return "save" if store_percent < 10.0 else "balanced"
    if store_percent < 12.0:
        return "save"
    if store_percent < target_reserve:
        rebuilding = net_last_lap_percent is not None and net_last_lap_percent >= 4.0
        return "balanced" if rebuilding else "save"
    if hit_ceiling_last_lap or store_percent >= surplus_threshold or in_attack_window:
        return "push"
    if (
        net_last_lap_percent is not None
        and net_last_lap_percent <= fast_drain_limit
        and store_percent < target_reserve + 20.0
    ):
        return "save"
    if deploy_cap_hit and store_percent >= 65.0:
        return "balanced"
    return "balanced"


def compute_ers_advice_f1_25(
    store_percent: float,
    deploy_mode: str,
    harvested_mguk_mj: float,
    harvested_mguh_mj: float,
    deployed_mj: float,
    net_last_lap_percent: float | None,
    current_lap: int,
    total_laps: int,
    track: TrackProfile | None = None,
    hit_ceiling_last_lap: bool = False,
    deployed_last_lap_mj: float | None = None,
    delta_to_car_ahead_s: float | None = None,
    neutralized: bool = False,
    lap_history: list[ErsLapPoint] | None = None,
) -> ErsAdviceF125:
    """Compute F1 25 ERS guidance using track energy profile, reserve floor, and battle gap."""
    profile = classify_track_energy_f1_25(track)
    base_reserve, surplus_threshold, fast_drain_limit = TRACK_TARGETS_25[profile]

    laps_left = max(total_laps - current_lap, 0) if total_laps > 0 else None
    if laps_left == 0:
        target_reserve = 0.0
    elif laps_left is not None and laps_left <= 3:
        target_reserve = round(min(20.0, base_reserve * (laps_left / 4.0)), 1)
    else:
        target_reserve = base_reserve

    in_attack_window = (
        not neutralized
        and delta_to_car_ahead_s is not None
        and 0.0 < delta_to_car_ahead_s <= ATTACK_WINDOW_SECONDS
    )
    deploy_cap_hit = (
        deployed_last_lap_mj is not None
        and deployed_last_lap_mj >= DEPLOY_CAP_WARNING_MJ
    )
    action = _choose_action_f1_25(
        store_percent=store_percent,
        target_reserve=target_reserve,
        surplus_threshold=surplus_threshold,
        fast_drain_limit=fast_drain_limit,
        net_last_lap_percent=net_last_lap_percent,
        laps_left=laps_left,
        hit_ceiling_last_lap=hit_ceiling_last_lap,
        deploy_cap_hit=deploy_cap_hit,
        in_attack_window=in_attack_window,
        neutralized=neutralized,
    )
    return ErsAdviceF125(
        track_profile=profile,
        store_percent=round(store_percent, 1),
        deploy_mode=deploy_mode,
        harvested_mguk_mj=round(max(harvested_mguk_mj, 0.0), 2),
        harvested_mguh_mj=round(max(harvested_mguh_mj, 0.0), 2),
        harvested_mj=round(
            max(harvested_mguk_mj, 0.0) + max(harvested_mguh_mj, 0.0), 2
        ),
        deployed_mj=round(max(deployed_mj, 0.0), 2),
        net_last_lap_percent=(
            round(net_last_lap_percent, 1) if net_last_lap_percent is not None else None
        ),
        target_reserve_percent=target_reserve,
        hit_ceiling_last_lap=hit_ceiling_last_lap,
        deploy_cap_hit_last_lap=deploy_cap_hit,
        delta_to_car_ahead_s=(
            round(delta_to_car_ahead_s, 2) if delta_to_car_ahead_s is not None else None
        ),
        in_attack_window=in_attack_window,
        lap_history=list(lap_history) if lap_history else [],
        action=action,
    )
