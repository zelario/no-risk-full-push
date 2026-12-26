"""Measure the laps the driver does in the game, turn by turn and segment by segment.

The turns come from data/tracks, which only describes the track. Everything about speed, braking,
throttle and gears comes from here.
  turn:    the corner itself, from the braking point to just after the apex.
  segment: the whole stretch from one turn to the next. Together they cover the full lap.

A lap is a list with one point every STEP_METRES from the finish line. Each point has time (s),
speed (km/h), throttle and brake (0 to 1) and gear. The laps of the driver also have the slip values.
"""

import statistics

STEP_METRES = 5
SPEED_POINT_METRES = 50  # entry and exit speeds are read this far from the turn
APEX_REACH_METRES = 80
BRAKING_REACH_METRES = 300  # a braking zone that starts earlier belongs to another turn
PASSAGE_BEFORE_METRES = (
    150  # the time through a turn always covers the same road, to compare laps
)
BRAKING = 0.1
FULL_THROTTLE = 0.95
# Slip values only mean something while the driver steers or presses the pedal.
# Handling thresholds. Starting values, to be tuned by feel.
CORNERING_STEER = 0.08
PEDAL_PRESSED = 0.3
WHEEL_SPIN_SLIP = 0.12
WHEEL_LOCK_SLIP = 0.15
SLOW_CORNER_LIMIT = 130  # km/h
MEDIUM_CORNER_LIMIT = 210
# Natural front-minus-rear slip angle (degrees) of a neutral car, by game version and speed band (slow, medium, fast).
NEUTRAL_BALANCE_DEGREES: dict[str, tuple[float, float, float]] = {
    "f1_25": (1.5, 1.7, 0.6),
    "f1_26": (1.8, 2.0, 0.8),
}
MINIMUM_POINTS = 3
MIN_CONSISTENCY_LAPS = 3
EXIT_SPEED_WEIGHT_S_PER_KMH = 0.005  # +10 km/h exit speed offsets 0.05 s of turn time
CONTINUOUS_FIELDS = (
    "time",
    "speed",
    "throttle",
    "steer",
    "brake",
    "rear_ratio",
    "front_ratio",
    "rear_slip",
    "front_slip",
    "wear_max",
)

Lap = list[dict]


def resample_lap(samples: Lap, length: float) -> Lap:
    """Turn the samples of a driven lap, in any rhythm, into one point every STEP_METRES."""
    lap, index = [], 0
    for step in range(round(length / STEP_METRES)):
        target = step * STEP_METRES
        while index + 1 < len(samples) and samples[index + 1]["distance"] <= target:
            index += 1
        here, after = samples[index], samples[min(index + 1, len(samples) - 1)]
        gap = after["distance"] - here["distance"]
        share = min(max((target - here["distance"]) / gap, 0), 1) if gap > 0 else 0
        point = dict(here)
        for field in CONTINUOUS_FIELDS:
            if (
                field in here
                and field in after
                and here[field] is not None
                and after[field] is not None
            ):
                point[field] = here[field] + (after[field] - here[field]) * share
        if "gear" in here and "gear" in after:
            point["gear"] = here["gear"] if share < 0.5 else after["gear"]
        lap.append(point)
    return lap


def find_braking_zones(lap: Lap) -> list[tuple[int, int]]:
    """Return the first and last point of every braking zone."""
    zones, start = [], None
    for index, point in enumerate(lap):
        if point["brake"] > BRAKING and start is None:
            start = index
        elif point["brake"] <= BRAKING and start is not None:
            zones.append((start, index))
            start = None
    return zones


def match_braking_zones(lap: Lap, places: list[int]) -> dict[int, tuple[int, int]]:
    """Give each braking zone to the first turn after its brake-weighted centre, keeping the longest per turn.

    Weighting by brake pressure keeps long trail braking through a chicane attached to the turn
    where heavy braking actually happened, while braking that starts just before a turn still goes
    to the next one.
    """
    matched = {}
    for start, end in find_braking_zones(lap):
        total_brake = sum(lap[index]["brake"] for index in range(start, end))
        anchor = (
            sum(index * lap[index]["brake"] for index in range(start, end))
            / total_brake
            if total_brake > 0
            else (start + end) / 2
        )
        position = next(
            (index for index, place in enumerate(places) if place >= anchor), None
        )
        if (
            position is None
            or (places[position] - start) * STEP_METRES > BRAKING_REACH_METRES
        ):
            continue
        longest = matched.get(position, (0, 0))
        if end - start > longest[1] - longest[0]:
            matched[position] = (start, end)
    return matched


def split_turn(lap: Lap, places: list[int], position: int) -> tuple[int, int, int]:
    """Return the first point, the slowest point and the last point of a turn."""
    place, last = places[position], len(lap) - 1
    reach_before = SPEED_POINT_METRES // STEP_METRES
    reach_after = APEX_REACH_METRES // STEP_METRES
    # Stop halfway to the turns on each side, so the slowest point belongs to this one.
    before = (place - places[position - 1]) // 2 if position else last
    after = (places[position + 1] - place) // 2 if position + 1 < len(places) else last
    window = range(
        max(place - min(reach_before, before), 0),
        min(place + min(reach_after, after), last) + 1,
    )
    apex = min(window, key=lambda index: lap[index]["speed"])
    speed_point = SPEED_POINT_METRES // STEP_METRES
    entry = max(place - speed_point, 0)
    exit_ = min(max(place, apex) + speed_point, place + after, last)
    return entry, apex, exit_


def measure_turns(lap: Lap, turns: list[tuple[str, float]]) -> list[dict]:
    """Measure every turn. turns has the number of each one and its metres from the finish line."""
    places = [min(round(distance / STEP_METRES), len(lap) - 1) for _, distance in turns]
    zones = match_braking_zones(lap, places)
    rows = []
    for position, (number, _) in enumerate(turns):
        place = places[position]
        entry, apex, exit_ = split_turn(lap, places, position)
        zone = zones.get(position)
        passage_end = min(
            place + (APEX_REACH_METRES + SPEED_POINT_METRES) // STEP_METRES,
            (
                (place + places[position + 1]) // 2
                if position + 1 < len(places)
                else len(lap) - 1
            ),
            len(lap) - 1,
        )
        full_throttle = next(
            (
                index
                for index in range(apex, len(lap))
                if lap[index]["throttle"] >= FULL_THROTTLE
            ),
            None,
        )
        rows.append(
            {
                "turn": number,
                "turn_time_s": round(
                    lap[exit_]["time"] - lap[zone[0] if zone else entry]["time"], 3
                ),
                "time_through_s": round(
                    lap[passage_end]["time"]
                    - lap[max(place - PASSAGE_BEFORE_METRES // STEP_METRES, 0)]["time"],
                    3,
                ),
                "braking_point_m": (place - zone[0]) * STEP_METRES if zone else None,
                "braking_distance_m": (
                    (zone[1] - zone[0]) * STEP_METRES if zone else None
                ),
                "entry_speed_kmh": round(lap[entry]["speed"]),
                "apex_speed_kmh": round(lap[apex]["speed"]),
                "exit_speed_kmh": round(lap[exit_]["speed"]),
                "apex_gear": round(lap[apex]["gear"]),
                "full_throttle_after_m": (
                    None
                    if full_throttle is None
                    else (full_throttle - apex) * STEP_METRES
                ),
            }
        )
    return rows


def measure_segments(lap: Lap, turns: list[tuple[str, float]]) -> list[dict]:
    """Measure every stretch between two turns, plus the first and the last one of the lap."""
    limits = (
        [0] + [round(distance / STEP_METRES) for _, distance in turns] + [len(lap) - 1]
    )
    names = ["start"] + [number for number, _ in turns] + ["finish"]
    rows = []
    for position in range(len(limits) - 1):
        start, end = limits[position], limits[position + 1]
        points = lap[start : end + 1]
        speeds, throttles, gears = (
            [point[name] for point in points] for name in ("speed", "throttle", "gear")
        )
        gears = [round(gear) for gear in gears]
        rows.append(
            {
                "segment": f"{names[position]}-{names[position + 1]}",
                "start_m": start * STEP_METRES,
                "length_m": (end - start) * STEP_METRES,
                "segment_time_s": round(points[-1]["time"] - points[0]["time"], 3),
                "mean_speed_kmh": round(statistics.fmean(speeds)),
                "maximum_speed_kmh": round(max(speeds)),
                "minimum_speed_kmh": round(min(speeds)),
                "mean_throttle_percent": round(100 * statistics.fmean(throttles)),
                "full_throttle_percent": round(
                    100
                    * sum(value >= FULL_THROTTLE for value in throttles)
                    / len(throttles)
                ),
                "lowest_gear": min(gears),
                "highest_gear": max(gears),
                "gear_changes": sum(
                    first != second for first, second in zip(gears, gears[1:])
                ),
            }
        )
    return rows


def neutral_offset(speed_kmh: float, version: str | None) -> float:
    """Return the neutral front-minus-rear slip offset (degrees) for this speed and game version."""
    if not version or version not in NEUTRAL_BALANCE_DEGREES:
        return 0.0
    slow, medium, fast = NEUTRAL_BALANCE_DEGREES[version]
    if speed_kmh < SLOW_CORNER_LIMIT:
        return slow
    if speed_kmh < MEDIUM_CORNER_LIMIT:
        return medium
    return fast


def measure_handling(lap: Lap, turns: list[tuple[str, float]]) -> list[dict]:
    """Say how the car behaved in every turn: raw balance before and after the apex, wheel spin and locking."""

    def balance(points: Lap) -> float | None:
        values = [
            point["front_slip"] - point["rear_slip"]
            for point in points
            if abs(point["steer"]) > CORNERING_STEER
        ]
        return statistics.fmean(values) if len(values) >= MINIMUM_POINTS else None

    def share(points: Lap, pedal: str, slip: str, limit: float) -> float | None:
        pressed = [point for point in points if point[pedal] > PEDAL_PRESSED]
        return (
            100 * sum(point[slip] > limit for point in pressed) / len(pressed)
            if len(pressed) >= MINIMUM_POINTS
            else None
        )

    places = [min(round(distance / STEP_METRES), len(lap) - 1) for _, distance in turns]
    rows = []
    for position, row in enumerate(measure_turns(lap, turns)):
        entry, apex, exit_ = split_turn(lap, places, position)
        if row["braking_point_m"]:
            entry = min(entry, places[position] - row["braking_point_m"] // STEP_METRES)
        turning_in = [
            point
            for point in lap[entry : apex + 1]
            if abs(point["steer"]) > CORNERING_STEER
        ]
        entry_points, exit_points = (
            lap[entry : apex + 1],
            lap[apex : max(exit_, apex) + 1],
        )
        entry_wear = lap[entry].get("wear_max")
        exit_wear = lap[exit_].get("wear_max")
        tyre_wear_delta = (
            round(max(0.0, exit_wear - entry_wear), 3)
            if entry_wear is not None and exit_wear is not None
            else None
        )
        rows.append(
            row
            | {
                "balance_entry": balance(entry_points),
                "balance_exit": balance(exit_points),
                "tyre_wear_delta": tyre_wear_delta,
                "braking_while_turning_percent": (
                    100
                    * sum(point["brake"] > PEDAL_PRESSED for point in turning_in)
                    / len(turning_in)
                    if len(turning_in) >= MINIMUM_POINTS
                    else None
                ),
                "mean_steer_percent": (
                    100 * statistics.fmean(abs(point["steer"]) for point in turning_in)
                    if len(turning_in) >= MINIMUM_POINTS
                    else None
                ),
                "max_steer_percent": (
                    100 * max(abs(point["steer"]) for point in turning_in)
                    if len(turning_in) >= MINIMUM_POINTS
                    else None
                ),
                "min_throttle_percent": (
                    100 * min(point["throttle"] for point in entry_points)
                    if entry_points
                    else None
                ),
                "front_lock_percent": share(
                    entry_points, "brake", "front_ratio", WHEEL_LOCK_SLIP
                ),
                "rear_lock_percent": share(
                    entry_points, "brake", "rear_ratio", WHEEL_LOCK_SLIP
                ),
                "wheel_spin_percent": share(
                    exit_points, "throttle", "rear_ratio", WHEEL_SPIN_SLIP
                ),
            }
        )
    return rows


def best_pass_score(row: dict) -> float:
    """Prefer fast turn passage that preserves exit speed for the following straight."""
    return (
        row["time_through_s"]
        - (row.get("exit_speed_kmh") or 0) * EXIT_SPEED_WEIGHT_S_PER_KMH
    )


def spread(values: list, decimals: int | None = None):
    known = [value for value in values if value is not None]
    if len(known) < MIN_CONSISTENCY_LAPS:
        return None
    value = statistics.pstdev(known)
    return round(value, decimals) if decimals is not None else round(value)


def median_of(values: list, decimals: int | None = None):
    known = [value for value in values if value is not None]
    if not known:
        return None
    value = statistics.median(known)
    return round(value, decimals) if decimals is not None else round(value)


def compare_with_fastest(laps: list[list[dict]]) -> list[dict]:
    """Compare the usual way through every turn with the best pass of the same driver.

    laps has the turn table of every lap. This is the only reference for braking points: the driver's own.
    With at least MIN_CONSISTENCY_LAPS laps, also reports per-turn spread for consistency.
    """
    if len(laps) < 2:
        return []
    rows = []
    for passes, mean in zip(zip(*laps), average_laps(laps)):
        fastest = min(passes, key=best_pass_score)
        last = passes[-1]
        row = {
            "turn": fastest["turn"],
            "laps": len(passes),
            "mean_time_lost_s": round(
                mean["time_through_s"] - fastest["time_through_s"], 3
            ),
            "last_time_lost_s": round(
                last["time_through_s"] - fastest["time_through_s"], 3
            ),
            "median_time_through_s": median_of(
                [p["time_through_s"] for p in passes], 3
            ),
            "std_time_through_s": spread([p["time_through_s"] for p in passes], 3),
            "std_braking_point_m": spread([p["braking_point_m"] for p in passes]),
            "std_entry_speed_kmh": spread([p["entry_speed_kmh"] for p in passes]),
            "fastest_full_throttle_after_m": fastest.get("full_throttle_after_m"),
            "last_full_throttle_after_m": last.get("full_throttle_after_m"),
            "fastest_min_throttle_percent": fastest.get("min_throttle_percent"),
            "mean_min_throttle_percent": mean.get("min_throttle_percent"),
            "last_min_throttle_percent": last.get("min_throttle_percent"),
        }
        for name in (
            "braking_point_m",
            "entry_speed_kmh",
            "apex_speed_kmh",
            "exit_speed_kmh",
        ):
            row |= {
                f"fastest_{name}": fastest[name],
                f"mean_{name}": mean[name],
                f"median_{name}": median_of([p[name] for p in passes]),
                f"last_{name}": last[name],
            }
        rows.append(row)
    return rows


def average_laps(laps: list[list[dict]]) -> list[dict]:
    """Join the same table of several laps into one with the mean of every value."""
    decimals = {
        "turn_time_s": 3,
        "time_through_s": 3,
        "segment_time_s": 3,
        "balance_entry": 1,
        "balance_exit": 1,
        "tyre_wear_delta": 3,
    }

    def join(name: str, values: list):
        known = [value for value in values if value is not None]
        if not known or isinstance(known[0], str):
            return known[0] if known else None
        mean = statistics.fmean(known)
        return round(mean, decimals[name]) if name in decimals else round(mean)

    return [
        {name: join(name, [row[name] for row in rows]) for name in rows[0]}
        for rows in zip(*laps)
    ]
