"""The laps of a driving session: what was measured on each one, and their average.

They only stay in memory, so they are gone when the app closes.
"""

import statistics
from typing import Literal

from pydantic import BaseModel, Field, computed_field

from src.lap_analysis import STEP_METRES, Lap, average_laps, neutral_offset
from src.models import SLIDERS, GameVersion, SetupSliders

WORST_TURNS = 3
REFERENCE_SPEED_KMH = 150.0


class TelemetrySummary(BaseModel):
    """Behaviour of the car over one or more laps."""

    lap_times: list[float]
    # Front minus rear slip angle, in degrees. Positive = understeer, negative = oversteer.
    balance_slow: float | None
    balance_medium: float | None
    balance_fast: float | None
    wheel_spin_percent: (
        float  # share of the time on throttle with the rear wheels spinning
    )
    front_lock_percent: (
        float  # share of the time on the brakes with a front wheel locking
    )
    rear_lock_percent: float
    top_speed: int  # km/h
    tyre_temperatures: list[int]  # inner, FL FR RL RR
    tyre_wear_per_lap: list[float] | None  # percent, FL FR RL RR


class TurnBalance(BaseModel):
    turn: str
    phase: Literal[
        "entry", "exit"
    ]  # before or after the apex, whichever is further from neutral
    balance: float  # raw front minus rear slip angle in degrees
    deviation: float  # balance minus the neutral offset for this speed and game version


def turn_severity(
    row: dict, phase: Literal["entry", "exit"], deviation: float
) -> float:
    """Weigh deviation from neutral by corner speed so fast corners outrank small hairpins."""
    speed = row.get(f"{phase}_speed_kmh") or row.get("apex_speed_kmh")
    weight = 0.5 + speed / (2 * REFERENCE_SPEED_KMH) if speed else 1.0
    return abs(deviation) * weight


def find_worst_turns(
    turns: list[dict], version: GameVersion | None = None
) -> list[TurnBalance]:
    """Return the turns where imbalance costs the most, each with its worst phase."""
    worst = []
    for row in turns:
        phases = []
        for phase in ("entry", "exit"):
            raw = row[f"balance_{phase}"]
            if raw is None:
                continue
            speed = row.get("apex_speed_kmh") or row.get(f"{phase}_speed_kmh") or 0
            deviation = round(raw - neutral_offset(speed, version), 2)
            phases.append(
                (
                    turn_severity(row, phase, deviation),
                    TurnBalance(
                        turn=row["turn"], phase=phase, balance=raw, deviation=deviation
                    ),
                )
            )
        if phases:
            worst.append(max(phases, key=lambda entry: entry[0]))
    return [
        turn
        for _, turn in sorted(worst, key=lambda entry: entry[0], reverse=True)[
            :WORST_TURNS
        ]
    ]


class LapView(BaseModel):
    """What the interface shows: the lap being driven, a finished lap or the average of the session."""

    version: GameVersion | None = Field(default=None, exclude=True)
    summary: TelemetrySummary | None = None
    turns: list[dict] = []  # empty when the track has no numbered turns

    @computed_field
    @property
    def worst_turns(self) -> list[TurnBalance]:
        return find_worst_turns(self.turns, self.version)


class LapTrace(BaseModel):
    """A whole lap to play again, with one value every step_m from the finish line."""

    step_m: int
    length_m: float
    time: list[float]  # seconds
    speed: list[int]  # km/h
    gear: list[int]
    throttle: list[float]  # 0 to 1
    brake: list[float]


def make_trace(lap: Lap, length: float) -> LapTrace:
    return LapTrace(
        step_m=STEP_METRES,
        length_m=length,
        time=[round(point["time"], 3) for point in lap],
        speed=[round(point["speed"]) for point in lap],
        gear=[point["gear"] for point in lap],
        throttle=[round(point["throttle"], 2) for point in lap],
        brake=[round(point["brake"], 2) for point in lap],
    )


class LapRecord(LapView):
    time: float  # seconds
    lap_number: int = 0
    stint: int = 1
    is_clean: bool = True
    max_wear_percent: float | None = None
    compound: str | None = None
    setup: SetupSliders | None = Field(
        exclude=True
    )  # None when the game did not send it
    trace: LapTrace = Field(exclude=True)  # big, so the interface asks for it apart


class Session(BaseModel):
    """One track, in one game and one type of session. Restarting it in the game does not clear the laps."""

    version: GameVersion
    track_id: str | None  # None for a mod track that the app does not know
    session_type: (
        int  # the number the game uses for practice, qualifying, race or time trial
    )
    laps: list[LapRecord] = []

    def laps_with_last_setup(self) -> list[LapRecord]:
        """Laps with another setup would hide what the last change did."""
        return [lap for lap in self.laps if lap.setup == self.laps[-1].setup]

    def setup_history(self, current_setup: SetupSliders | None = None) -> list[dict]:
        """Return a compact summary of each setup block tried in this session."""
        blocks: list[tuple[SetupSliders | None, list[LapRecord]]] = []
        for lap in self.laps:
            if blocks and blocks[-1][0] == lap.setup:
                blocks[-1][1].append(lap)
            else:
                blocks.append((lap.setup, [lap]))
        has_prior_change = len(blocks) >= 2 or (
            len(blocks) == 1
            and current_setup is not None
            and blocks[0][0] != current_setup
        )
        if not has_prior_change:
            return []
        rows = []
        previous_setup: SetupSliders | None = None
        for index, (block_setup, block_laps) in enumerate(blocks, start=1):
            if index == 1:
                diff = "initial"
            elif previous_setup is not None and block_setup is not None:
                changed = [
                    f"{name} {getattr(previous_setup, name):g}->{getattr(block_setup, name):g}"
                    for name in SLIDERS
                    if getattr(previous_setup, name) != getattr(block_setup, name)
                ]
                diff = "; ".join(changed) if changed else "none"
            else:
                diff = "unknown"
            summary = average_views(block_laps).summary
            rows.append(
                {
                    "block": index,
                    "laps": len(block_laps),
                    "best_lap_s": min(lap.time for lap in block_laps),
                    "mean_lap_s": round(
                        statistics.fmean(lap.time for lap in block_laps), 3
                    ),
                    "top_speed": summary.top_speed if summary else None,
                    "balance_slow": summary.balance_slow if summary else None,
                    "balance_medium": summary.balance_medium if summary else None,
                    "balance_fast": summary.balance_fast if summary else None,
                    "wheel_spin_percent": (
                        summary.wheel_spin_percent if summary else None
                    ),
                    "front_lock_percent": (
                        summary.front_lock_percent if summary else None
                    ),
                    "rear_lock_percent": summary.rear_lock_percent if summary else None,
                    "changes_from_previous": diff,
                }
            )
            previous_setup = block_setup
        return rows

    def stint_turn_deltas(self) -> list[dict]:
        """Compare turn-by-turn averages of the latest setup block against the previous block."""
        blocks: list[tuple[SetupSliders | None, list[LapRecord]]] = []
        for lap in self.laps:
            if blocks and blocks[-1][0] == lap.setup:
                blocks[-1][1].append(lap)
            else:
                blocks.append((lap.setup, [lap]))
        if len(blocks) < 2:
            return []
        previous_turns = {
            row["turn"]: row for row in average_views(blocks[-2][1], self.version).turns
        }
        current_turns = average_views(blocks[-1][1], self.version).turns
        deltas: list[dict] = []
        for row in current_turns:
            prev = previous_turns.get(row["turn"])
            if not prev:
                continue

            def diff(field: str, decimals: int = 2) -> float | None:
                now_val, prev_val = row.get(field), prev.get(field)
                if now_val is None or prev_val is None:
                    return None
                return round(now_val - prev_val, decimals)

            deltas.append(
                {
                    "turn": row["turn"],
                    "delta_time_through_s": diff("time_through_s", 3),
                    "delta_apex_kmh": diff("apex_speed_kmh", 0),
                    "delta_exit_kmh": diff("exit_speed_kmh", 0),
                    "delta_entry_deg": diff("balance_entry", 1),
                    "delta_exit_deg": diff("balance_exit", 1),
                    "delta_wheel_spin_pct": diff("wheel_spin_percent", 0),
                }
            )
        return deltas

    @computed_field
    @property
    def average(self) -> LapView:
        return average_views(self.laps_with_last_setup(), self.version)


def average_views(laps: list[LapRecord], version: GameVersion | None = None) -> LapView:
    """Return the mean of all laps. The top speed is the highest one."""
    if not laps:
        return LapView(version=version)
    summaries = [lap.summary for lap in laps]

    def mean(name: str) -> float | None:
        known = [
            value
            for summary in summaries
            if (value := getattr(summary, name)) is not None
        ]
        return round(statistics.fmean(known), 2) if known else None

    def mean_of_wheels(name: str, decimals: int | None) -> list | None:
        known = [
            value
            for summary in summaries
            if (value := getattr(summary, name)) is not None
        ]
        return (
            [round(statistics.fmean(wheel), decimals) for wheel in zip(*known)]
            if known
            else None
        )

    summary = TelemetrySummary(
        lap_times=[lap.time for lap in laps],
        balance_slow=mean("balance_slow"),
        balance_medium=mean("balance_medium"),
        balance_fast=mean("balance_fast"),
        wheel_spin_percent=round(mean("wheel_spin_percent"), 1),
        front_lock_percent=round(mean("front_lock_percent"), 1),
        rear_lock_percent=round(mean("rear_lock_percent"), 1),
        top_speed=max(summary.top_speed for summary in summaries),
        tyre_temperatures=mean_of_wheels("tyre_temperatures", None),
        tyre_wear_per_lap=mean_of_wheels("tyre_wear_per_lap", 2),
    )
    return LapView(
        version=version,
        summary=summary,
        turns=average_laps([lap.turns for lap in laps if lap.turns] or [[]]),
    )
