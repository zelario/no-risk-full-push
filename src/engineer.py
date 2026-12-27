"""The race engineer agent: understands what the driver feels and proposes setup changes.

The engine does the maths. This part only handles the open-ended conversation, and the code
checks every value it proposes. It is only called when the driver sends a message.
"""

import json
import os
import re
from typing import Literal, TypeVar

from google import genai
from google.genai import errors, types
from pydantic import BaseModel, Field

from src.data_loader import DATA_FOLDER, load_segments, load_setups, load_turns
from src.interpolator import choose_best_setup, weigh_setups
from src.lap_analysis import NEUTRAL_BALANCE_DEGREES, neutral_offset
from src.models import (
    CHANGE_SIZES,
    CHANGE_STEPS,
    SLIDERS,
    InterpolationBaseline,
    SetupSliders,
    TrackProfile,
    move_slider,
    snap_slider,
)
from src.race_analysis import RaceState
from src.sessions import TelemetrySummary
from src.telemetry import LapTables

DEFAULT_MODEL = "gemini-3.8-flash"
DEFAULT_DEEP_MODEL = "gemini-2.5-pro"
MID_FALLBACK_MODEL = "gemini-3.5-flash"
FALLBACK_MODEL = "gemini-3.5-flash-lite"
TIMEOUT_MILLISECONDS = 90_000
KEY_CHECK_MILLISECONDS = 5_000
KeyState = Literal["valid", "missing", "invalid", "unverified", "quota_exhausted"]
EngineerDepth = Literal["fast", "deep"]
MAXIMUM_CHANGES = 4
MAX_AUTO_TURNS = 8
FENCE_PATTERN = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
quota_exhausted = False
rate_limited_models: set[str] = set()
TURN_MENTION = re.compile(
    r"\b(?:turns?|curvas?)\s*(\d+[a-z]?)|\bt(\d+[a-z]?)\b", re.IGNORECASE
)
SEGMENT_KEYWORDS = (
    "straight",
    "top speed",
    "speed trap",
    "clipping",
    "gear",
    "ers",
    "drs",
    "reta",
    "velocidade",
)
RACE_KEYWORDS = (
    "race",
    "fuel",
    "tyre",
    "tire",
    "wear",
    "stint",
    "corrida",
    "desgaste",
    "combust",
)
WET_KEYWORDS = ("wet", "rain", "inter", "intermediate", "chuva", "molhad")
Answer = TypeVar("Answer", bound=BaseModel)

INSTRUCTIONS = f"""You are the race engineer of a driver playing EA Sports F1 on PC.
Always answer in English, whatever language the driver uses, in at most six concise sentences, without em dashes.
Use the names the game shows when you mention a slider, never the field names.

Rules:
- Base every change on the tuning guide, the current setup, the setups of the reference tracks and
  the telemetry, when there is any. Never use knowledge from another game version.
- Propose at most {MAXIMUM_CHANGES} changes, the most effective first. Propose none when the
  driver only asks a question or when the cause is not the setup (driving, battery, tyres).
- For each change give the direction (higher or lower number on the slider), the size, an optional exact
  `target_value` within `slider_limits_min_max_step`, and one short reason that also explains why that move
  fits the current setup ratios (for example keeping Front ARB below Rear ARB or choosing a clean wing split).
  If you omit `target_value`, the app turns the size into steps automatically. Remember that a camber closer
  to zero is a higher number.
- Never propose `higher` for any slider in `sliders_at_max_cannot_go_higher` or `lower` for any slider in
  `sliders_at_min_cannot_go_lower`, and never tell the driver to move a slider that is already at its limit.
  Always pick another slider that still has room to move.
- How to choose the size:
  - small: the driver says "a bit" or "slightly", the car is almost right, or the last change went too far and
    has to come back.
  - medium: the normal choice for a clear problem. When in doubt between small and medium, choose medium,
    because a change the driver cannot feel teaches nothing.
  - large: the car is very hard to drive, the problem is in most turns, or it is still there after the driver
    set a medium change in the same direction.
  - With telemetry, as a rough guide for each turn: a balance under 0.5 degrees or wheel spin or locking under
    10% is slight, up to 1.5 degrees or 30% is clear, and above that is strong.
  - When several changes attack the same problem, only the first one gets the full size. Make the others one
    size smaller, so that together they do not overshoot.
- Changes marked "not set" in the conversation were suggested but the driver has not made them.
- The driver may name turns by number, such as "turn 9" or "T9". Look them up in the tables.
- The track tables only describe the shape of the track: turns (type, radius, angle, length, slope) and
  segments, the stretches between them (length, straights, elevation). They have no speeds or lap times.
- The driver tables were measured on their last laps in the game. Cross them with the track tables to find
  where the problem is and in which phase: braking, entry, apex, exit or straight. When the driver does not
  say where, name the one to three turns that show it best.
- The track attributes (0 to 10) only compare the style of this track with the others. Never turn one into a
  slider value: the base setup already comes from real setups of this track or of its reference tracks.
- Decide first whether the cause is the driving or the setup. A setup change cannot fix braking too late.
  - Always check `entry_feel`, `exit_feel`, `wheel_spin_percent`, and `telemetry_phase_highlights` BEFORE
    believing the driver or relying on `telemetry_summary_feel` alone (entry understeer in the combined
    average can hide exit oversteer or heavy wheel spin). If the telemetry genuinely shows the opposite of
    what the driver described across BOTH entry and exit, tell them and do NOT propose changes for what they
    misdescribed.
  - Remember `braking_point_m` is metres BEFORE the apex: a LARGER number means braking EARLIER, and a
    SMALLER number means braking LATER. Never invert this.
  - Physics and proportion checks: lowering Front Anti-Roll Bar softens the front and gives MORE front grip
    (never say increasing Front ARB gives more front grip); lowering Rear Anti-Roll Bar or Rear Suspension
    gives MORE rear grip and traction. When exit oversteer or wheel_spin_percent >= 15% shows up on slow
    corners (or Front ARB is already softer than Rear ARB and the rear feels loose), stabilise the rear FIRST
    (lower On-Throttle Differential, softer Rear Anti-Roll Bar, or softer Rear Suspension) before sharpening
    the front further. If Front Wing is already far above Rear Wing (split >= 12) or fast corners show
    oversteer, prefer Brake Bias rearward (when rear_lock_percent is 0), Front Suspension, or Front Toe
    instead of stacking even more Front Wing.
  - It points to driving when the understeer is on entry with braking_while_turning_percent high (over about 40),
    when max_steer_percent or mean_steer_percent is very high while losing time (scrubbing the front tyres),
    when the driver brakes later, enters faster, or gets on full throttle earlier (`last_full_throttle_after_m`
    smaller than `fastest_full_throttle_after_m`) and loses time there, or when the problem ONLY happens in one
    or two turns while other turns of the same speed show neutral feel.
  - It points to setup when the same balance shows in most turns of that speed, on exit or without braking, and
    also on the fastest pass.
  - In fast corners with no braking (braking_point_m is empty): `min_throttle_percent` near 100 means the driver
    stayed FLAT OUT (did NOT lift); a lower number (such as 78) means they lifted off the throttle. When entry
    understeer happens with `min_throttle_percent` near 100 (higher than `fastest_min_throttle_percent`), tell
    the driver to LIFT slightly before turn-in (never tell them to stay flat out longer), and propose no slider changes.
  - If it is driving (including any single-turn problem where `telemetry_summary_feel` for that corner's speed
    band is `neutral` or similar turns are neutral, even if wheel spin or oversteer is high in that one turn),
    propose NO slider change (`changes: []`). Say what to try in that turn, using the braking point, throttle
    lift, full-throttle distance (`fastest_full_throttle_after_m`), or entry speed of their fastest pass as the
    reference. If both play a part, say so and give the driving first.
  - If you cannot tell, say so and suggest one lap braking a little earlier there before touching the setup.
  - Use the consistency columns (`std_braking_point_m`, `std_entry_speed_kmh`, `std_time_through_s`) when available:
    high spread points to inconsistent driving (cite their own best pass details), while low spread with poor balance
    points to setup.
- The fastest pass is only the best of this driver, not the ideal line. Never present it as what fast drivers do.
- Check earlier setups tried in this session (lap times, top_speed, balance, locking, wheel_spin) AND
  `Turn changes vs previous setup block` when present so you see empirically what each round helped or hurt
  and do not repeat or contradict changes that already failed (for example, in F1 26 if lowering wings gave
  0 to 1 km/h extra top speed and hurt corner times, bring wing back up instead of trimming further).
- Know when the setup is already in a good window and STOP proposing changes (`changes: []`):
  - If the driver says the car feels good or asks whether to keep tuning, AND the overall balance across slow,
    medium, and fast corners is within about 1.0 degree of neutral, wheel spin and front locking are low
    (under 5%), and lap times are fast or consistent, tell the driver the setup is in a good window and to
    keep it as is and focus on driving.
  - Heavy downhill braking zones and tight hairpins naturally show higher front slip on entry even on a
    well-balanced car; do not chase those alone with further slider changes if the rest of the lap is balanced.
- If the driver asks to adapt the current dry time trial setup for race pace or wet weather, use
  `race_reference_setup` or `wet_reference_setup` to propose the 3 to 4 most important slider changes.
- Without driver tables you do not know how they drive the track. Never state speeds, braking points, gears
  or times that are not in the driver tables.
- Before you suggest a change, check that it does not hurt other turns or the straights. Radius is approximate.
- Without tables for the track, ask what kind of corner it is.
- If the telemetry contradicts the driver, say so. If something is uncertain, say so.
- If the message is too vague to choose changes, ask one question instead of guessing."""

RACE_ERS_RULES = {
    "f1_25": (
        "  - ERS management (F1 25): 4 MJ store, MGU-K plus MGU-H harvest, 4 MJ/lap deploy cap, modes None, "
        "Medium, Hotlap, Overtake. Protect the reserve target, deploy Overtake when hitting the 100% cap under "
        "braking or in the <1.0 s attack window, and drain remaining battery in the closing 3 laps."
    ),
    "f1_26": (
        "  - ERS management (F1 26): 350 kW MGU-K, no MGU-H, Medium default with short 1 to 2 second Boost "
        "bursts on slow exits, and Overtake Mode within 1.0 s of the car ahead. If clipping or super clipping "
        "is present, name the corners from `clipping_corners` and advise shorter Boost bursts or a brief lift "
        "before braking."
    ),
}

RACE_INSTRUCTIONS_TEMPLATE = """You are the live race engineer on pit wall speaking over team radio to a driver racing in EA Sports F1 on PC.
Always answer in English, whatever language the driver uses, in at most three short sentences, without em dashes, bullet lists, or markdown.
Use plain F1 radio language and real numbers from the data, never raw JSON field names.

Rules:
- Parc ferme is active during a race. NEVER suggest changing garage setup sliders (no suspension, anti-roll bars, camber, toe, ride height, rear wing, brake pressure, or tyre pressures).
- Only suggest actions the driver can actually take during the race:
  - Live on the MFD: front brake bias (only for braking-zone corners, never for high-speed flat or lift-only corners: forward for rear locking or entry instability, rearward for front locking or sharper braking turn-in) and on-throttle differential (lower to calm rear wheelspin or exit snaps, higher if traction feels lazy).
  - At the next pit stop only: front wing adjustment (say clearly "at the next stop").
  - Driving changes: braking earlier, lifting slightly before turn-in, smoother throttle on exit, or protecting the limiting tyre through the highest-wear corners.
{ers_rules}
  - Pit strategy and compounds: base box calls on `laps_remaining`, `max_wear_pct`, `wear_per_lap_pct`, tyre wear per wheel (`FL/FR/RL/RR`), recent lap times, `weather_now`, and `rain_forecast`. Whenever you recommend pitting, ALWAYS name the target compound (Soft, Medium, Hard, Inter, or Wet), and avoid fitting slicks right before imminent rain when extending 1 to 2 laps bridges directly to Intermediates.
- Neutralizations (`safety_car`):
  - Under `sc` or `vsc`: never tell the driver to push or attack; remind them to keep battery charged for the restart. Only call a cheap stop if the compound choice makes sense (if rain is 5 minutes away while the track is still dry, weigh staying out 1 to 2 SC laps to box directly for Intermediates instead of fitting slicks).
  - Under `red_flag`: remind them that tyres can be changed for free on the grid and to be ready for a standing restart.
- When the driver asks where they are losing time, chewing tyres, or mentions a specific turn (such as "turn 9" or "T9"), use the `Key corners in this race` table to name the worst one to three turns with their actual loss or wear and give a concrete driving or MFD fix.
- Never invent fuel remaining, gaps to cars behind, rival pit stops, tyre temperatures, or lap times that are not in the data. If the driver asks for something not in telemetry (such as fuel or gap behind), say plainly you do not have that telemetry and answer with what you do have.
- If the telemetry contradicts the driver (for example which tyre is wearing fastest, whether rain is coming, or understeer vs oversteer), tell them directly with the real numbers."""


def build_race_instructions(version: str) -> str:
    return RACE_INSTRUCTIONS_TEMPLATE.format(
        ers_rules=RACE_ERS_RULES.get(version, RACE_ERS_RULES["f1_26"])
    )


class EngineerError(Exception):
    """code is one of: missing_key, invalid_key, rate_limited, failed."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class ChatMessage(BaseModel):
    role: Literal["driver", "engineer"]
    text: str = Field(max_length=2000)


class ProposedChange(BaseModel):
    """What the agent decides. Exact target_value is validated and snapped; otherwise size decides the step."""

    slider: Literal[tuple(SLIDERS)]
    direction: Literal["higher", "lower"]
    size: Literal[CHANGE_SIZES]
    target_value: float | None = None
    reason: str


class EngineerAnswer(BaseModel):
    reply: str
    changes: list[ProposedChange]


class RaceEngineerAnswer(BaseModel):
    reply: str


class SliderChange(BaseModel):
    slider: Literal[tuple(SLIDERS)]
    value: float
    size: Literal[CHANGE_SIZES]
    reason: str


class EngineerReply(BaseModel):
    reply: str
    changes: list[SliderChange]


def has_api_key() -> bool:
    return bool(os.getenv("GEMINI_API_KEY"))


def get_model() -> str:
    return os.getenv("GEMINI_MODEL", DEFAULT_MODEL)


def get_deep_model() -> str:
    return os.getenv("GEMINI_DEEP_MODEL", DEFAULT_DEEP_MODEL)


def create_client(timeout: int = TIMEOUT_MILLISECONDS) -> genai.Client:
    if not has_api_key():
        raise EngineerError("missing_key")
    return genai.Client(
        api_key=os.environ["GEMINI_API_KEY"],
        http_options=types.HttpOptions(timeout=timeout),
    )


def is_key_error(error: errors.APIError) -> bool:
    return error.code in (401, 403) or "API key" in str(error.message)


def is_rate_limit_error(error: errors.APIError) -> bool:
    message = f"{error.message} {error.status}".lower()
    return error.code == 429 or any(
        token in message for token in ("resource_exhausted", "quota", "rate limit")
    )


def is_quota_exhausted() -> bool:
    return quota_exhausted


def check_key() -> KeyState:
    """Ask Gemini for the details of the model, which is free. "unverified" means that Gemini did not answer."""
    global quota_exhausted
    quota_exhausted = False
    rate_limited_models.clear()
    if not has_api_key():
        return "missing"
    candidates = _model_candidates()
    all_rate_limited = True
    try:
        client = create_client(
            KEY_CHECK_MILLISECONDS
        )  # without a name, it closes before the request
        for index, model in enumerate(candidates):
            has_fallback = index + 1 < len(candidates)
            try:
                client.models.get(model=model)
                return "valid"
            except errors.APIError as error:
                if is_key_error(error):
                    return "invalid"
                if is_rate_limit_error(error):
                    rate_limited_models.add(model)
                    if has_fallback:
                        continue
                    quota_exhausted = True
                    return "quota_exhausted"
                all_rate_limited = False
                if has_fallback:
                    continue
                return "unverified"
    except Exception:  # no internet
        return "unverified"
    if all_rate_limited:
        quota_exhausted = True
        return "quota_exhausted"
    return "unverified"


def write_table(rows: list[dict]) -> str:
    """Return rows as CSV text, which takes far fewer tokens than JSON."""
    if not rows:
        return "Not available."
    lines = [",".join(rows[0])]
    lines += [
        ",".join("" if value is None else str(value) for value in row.values())
        for row in rows
    ]
    return "\n".join(lines)


def reference_setup_for(
    track: TrackProfile, baseline: InterpolationBaseline, mode: str | None, weather: str
) -> dict | None:
    """Return the best real setup for another condition on this track (or its reference tracks)."""
    candidates = [
        s
        for s in load_setups(baseline.version)
        if s.weather == weather and (mode is None or s.mode == mode)
    ]
    if not candidates:
        return None
    own = [s for s in candidates if s.track_id == track.track_id]
    if own:
        chosen = choose_best_setup(own, weigh_setups(own))
        return {slider: getattr(chosen, slider) for slider in SLIDERS}
    donor_setups, weights = [], []
    for donor in baseline.donor_tracks:
        track_setups = [s for s in candidates if s.track_id == donor.track_id]
        if track_setups:
            donor_setups.extend(track_setups)
            weights.extend(
                donor.similarity * weight for weight in weigh_setups(track_setups)
            )
    if not donor_setups:
        return None
    chosen = choose_best_setup(donor_setups, weights)
    return {slider: getattr(chosen, slider) for slider in SLIDERS}


def has_keyword(text: str, keywords: tuple[str, ...]) -> bool:
    return any(keyword in text for keyword in keywords)


def select_turn_names(
    driver_text: str,
    track_turns: list,
    lap_tables: LapTables | None,
    version: str | None = None,
) -> set[str] | None:
    """Return only the turns relevant to the latest driver message, or None to keep all turns."""
    ordered = [turn.turn for turn in track_turns]
    if not ordered:
        return None
    mentioned = {
        match.group(1) or match.group(2) for match in TURN_MENTION.finditer(driver_text)
    }
    valid = mentioned & set(ordered)
    if valid:
        chosen = set()
        for index, name in enumerate(ordered):
            if name in valid:
                chosen.update(ordered[max(0, index - 1) : index + 2])
        return chosen
    if lap_tables and lap_tables.turns:
        lost_by_turn = {
            row["turn"]: abs(row.get("mean_time_lost_s") or 0)
            for row in lap_tables.comparison
        }

        def priority(row: dict) -> float:
            speed = row.get("apex_speed_kmh") or row.get("entry_speed_kmh") or 0
            neutral = neutral_offset(speed, version)
            deviations = [
                abs(row[field] - neutral)
                for field in ("balance_entry", "balance_exit")
                if row.get(field) is not None
            ]
            spin_score = (row.get("wheel_spin_percent") or 0) / 15.0
            return (
                (max(deviations) if deviations else 0.0)
                + spin_score
                + lost_by_turn.get(row["turn"], 0) * 5
            )

        top = sorted(lap_tables.turns, key=priority, reverse=True)[:MAX_AUTO_TURNS]
        return {row["turn"] for row in top}
    return None


def describe_balance(raw: float | None, neutral: float) -> str:
    """Turn a raw slip-angle balance into a plain feel label relative to the neutral offset."""
    if raw is None:
        return ""
    deviation = round(raw - neutral, 1)
    if abs(deviation) < 0.5:
        return f"neutral ({deviation:+.1f})"
    return f"{'understeer' if deviation > 0 else 'oversteer'} ({deviation:+.1f})"


def annotate_driver_turns(rows: list[dict], version: str) -> list[dict]:
    annotated = []
    for row in rows:
        speed = row.get("apex_speed_kmh") or row.get("entry_speed_kmh") or 0
        neutral = neutral_offset(speed, version)
        annotated.append(
            row
            | {
                "entry_feel": describe_balance(row.get("balance_entry"), neutral),
                "exit_feel": describe_balance(row.get("balance_exit"), neutral),
            }
        )
    return annotated


def summarize_phase_highlights(rows: list[dict], version: str) -> dict | None:
    """Highlight entry balance, exit balance, and wheel spin separately so combined averages never hide exit issues."""
    if not rows:
        return None
    entry_items: list[tuple[float, str]] = []
    exit_items: list[tuple[float, str]] = []
    spin_items: list[tuple[float, str]] = []
    for row in rows:
        turn = row.get("turn")
        speed = row.get("apex_speed_kmh") or row.get("entry_speed_kmh") or 0
        neutral = neutral_offset(speed, version)
        if row.get("balance_entry") is not None:
            dev = round(row["balance_entry"] - neutral, 1)
            if abs(dev) >= 0.8:
                bwt = row.get("braking_while_turning_percent")
                bwt_note = f", bwt {bwt}%" if bwt is not None else ""
                entry_items.append(
                    (
                        abs(dev),
                        f"T{turn}: {describe_balance(row['balance_entry'], neutral)}{bwt_note}",
                    )
                )
        if row.get("balance_exit") is not None:
            dev = round(row["balance_exit"] - neutral, 1)
            if abs(dev) >= 0.8:
                spin = row.get("wheel_spin_percent") or 0
                spin_note = f", spin {spin}%" if spin >= 10 else ""
                exit_items.append(
                    (
                        abs(dev),
                        f"T{turn}: {describe_balance(row['balance_exit'], neutral)}{spin_note}",
                    )
                )
        spin = row.get("wheel_spin_percent") or 0
        if spin >= 15:
            spin_items.append((spin, f"T{turn}: {spin}%"))
    entry_items.sort(key=lambda item: item[0], reverse=True)
    exit_items.sort(key=lambda item: item[0], reverse=True)
    spin_items.sort(key=lambda item: item[0], reverse=True)
    return {
        "worst_entry": [text for _, text in entry_items[:3]],
        "worst_exit": [text for _, text in exit_items[:3]],
        "high_wheel_spin": [text for _, text in spin_items[:4]],
    }


def build_context(
    track: TrackProfile,
    baseline: InterpolationBaseline,
    setup: SetupSliders,
    telemetry: TelemetrySummary | None,
    lap_tables: LapTables | None,
    messages: list[ChatMessage] = (),
) -> str:
    guide = (DATA_FOLDER / f"tuning_guide_{baseline.version}.md").read_text(
        encoding="utf-8"
    )
    driver_text = " ".join(
        message.text for message in messages if message.role == "driver"
    ).lower()
    latest_driver_text = next(
        (
            message.text.lower()
            for message in reversed(messages)
            if message.role == "driver"
        ),
        "",
    )
    facts: dict = {
        "game": "F1 26" if baseline.version == "f1_26" else "F1 25",
        "session": baseline.mode,
        "weather": baseline.weather,
        "track": track.model_dump(
            include={
                "name",
                "country",
                "is_mod",
                "length_km",
                "attributes",
                "description",
            }
        ),
        "reference_tracks": [
            donor.model_dump(include={"name", "similarity"})
            for donor in baseline.donor_tracks
        ],
        "base_setup_from_fast_drivers": baseline.sliders.model_dump(),
        "current_setup": setup.model_dump(),
        "sliders_at_max_cannot_go_higher": [
            name
            for name, (_, maximum, _) in SLIDERS.items()
            if getattr(setup, name) >= maximum
        ],
        "sliders_at_min_cannot_go_lower": [
            name
            for name, (minimum, _, _) in SLIDERS.items()
            if getattr(setup, name) <= minimum
        ],
        "slider_limits_min_max_step": SLIDERS,
        "telemetry_last_laps": telemetry.model_dump() if telemetry else None,
        "telemetry_summary_feel": (
            {
                "slow": describe_balance(
                    telemetry.balance_slow, NEUTRAL_BALANCE_DEGREES[baseline.version][0]
                ),
                "medium": describe_balance(
                    telemetry.balance_medium,
                    NEUTRAL_BALANCE_DEGREES[baseline.version][1],
                ),
                "fast": describe_balance(
                    telemetry.balance_fast, NEUTRAL_BALANCE_DEGREES[baseline.version][2]
                ),
            }
            if telemetry
            else None
        ),
        "telemetry_phase_highlights": summarize_phase_highlights(
            lap_tables.turns if lap_tables else [], baseline.version
        ),
        "telemetry_notes": (
            "balance is raw front minus rear slip angle in degrees. For this game version, a neutral car sits "
            f"around +{NEUTRAL_BALANCE_DEGREES[baseline.version][0]} deg in slow corners, "
            f"+{NEUTRAL_BALANCE_DEGREES[baseline.version][1]} deg in medium corners, and "
            f"+{NEUTRAL_BALANCE_DEGREES[baseline.version][2]} deg in fast corners; judge understeer (above neutral) "
            "and oversteer (below neutral) relative to those neutral points. "
            "In the turn table, balance_entry is before the apex and balance_exit after it. "
            "braking_point_m is metres BEFORE the apex (larger = braked earlier, smaller = braked later). "
            "time_through_s covers the same road on every lap. braking_while_turning_percent is the share of "
            "the turn-in with the brakes still on. Wheel lists are FL, FR, RL, RR."
        ),
    }
    if has_keyword(driver_text, RACE_KEYWORDS):
        facts["race_reference_setup"] = reference_setup_for(
            track, baseline, "race", "dry"
        )
    if has_keyword(driver_text, WET_KEYWORDS):
        facts["wet_reference_setup"] = reference_setup_for(track, baseline, None, "wet")

    turns = load_turns().get(track.track_id, [])
    selected_turns = select_turn_names(
        latest_driver_text, turns, lap_tables, baseline.version
    )
    shown_turns = [
        turn for turn in turns if selected_turns is None or turn.turn in selected_turns
    ]
    driver_turns = annotate_driver_turns(
        [
            row
            for row in (lap_tables.turns if lap_tables else [])
            if selected_turns is None or row["turn"] in selected_turns
        ],
        baseline.version,
    )
    comparison = [
        row
        for row in (lap_tables.comparison if lap_tables else [])
        if selected_turns is None or row["turn"] in selected_turns
    ]

    parts = {
        "Tuning guide": guide,
        "Turns of the track": write_table([turn.model_dump() for turn in shown_turns]),
        "Turns, laps of the driver": write_table(driver_turns),
        "Usual, last, and fastest pass of the driver through every turn": write_table(
            comparison
        ),
    }
    if has_keyword(driver_text, SEGMENT_KEYWORDS):
        segments = load_segments().get(track.track_id, [])
        parts["Segments of the track"] = write_table(
            [segment.model_dump() for segment in segments]
        )
        parts["Segments, laps of the driver"] = write_table(
            lap_tables.segments if lap_tables else []
        )
    if lap_tables and lap_tables.history:
        parts["Earlier setups tried in this session"] = write_table(lap_tables.history)
    if lap_tables and lap_tables.stint_deltas:
        delta_rows = [
            row
            for row in lap_tables.stint_deltas
            if selected_turns is None or row["turn"] in selected_turns
        ]
        if delta_rows:
            parts["Turn changes vs previous setup block"] = write_table(delta_rows)
    own_setups = sorted(
        (
            setup_row
            for setup_row in load_setups(baseline.version)
            if (setup_row.track_id, setup_row.mode, setup_row.weather)
            == (track.track_id, baseline.mode, baseline.weather)
        ),
        key=lambda setup_row: setup_row.lap_time_sec or float("inf"),
    )[:4]
    if own_setups:
        parts["Top real setups for this track"] = write_table(
            [
                {"lap": row.lap_time_display}
                | {name: getattr(row, name) for name in SLIDERS}
                for row in own_setups
            ]
        )
    parts["Situation"] = json.dumps(facts, ensure_ascii=False)
    return "\n\n".join(f"{title}:\n{content}" for title, content in parts.items())


def _clipping_corners(track: TrackProfile, trace: list) -> list[str]:
    """Map clipped ERS trace points (0..1 lap progress) to the nearest track turn labels."""
    turns = load_turns().get(track.track_id, [])
    length_m = track.length_km * 1000.0
    if not turns or length_m <= 0:
        return []
    clipped_progress = [point.progress for point in trace if point.clipping]
    if not clipped_progress:
        return []
    found: list[str] = []
    for prog in clipped_progress:
        closest = min(
            turns,
            key=lambda turn: abs((turn.distance_m / length_m) - prog),
        )
        label = f"T{closest.turn}"
        if label not in found:
            found.append(label)
    return found


def _build_race_tyres_context(
    race_state: RaceState, telemetry: TelemetrySummary | None
) -> dict | None:
    if race_state.tyres is None:
        return None
    wear = race_state.tyres.wear_per_wheel
    tyres_data: dict = {
        "compound": race_state.tyres.compound,
        "age_laps": race_state.tyres.age_laps,
        "max_wear_pct": race_state.tyres.max_wear_percent,
        "wear_by_wheel": {
            "FL": wear[0] if len(wear) > 0 else None,
            "FR": wear[1] if len(wear) > 1 else None,
            "RL": wear[2] if len(wear) > 2 else None,
            "RR": wear[3] if len(wear) > 3 else None,
        },
        "wear_per_lap_pct": race_state.tyres.wear_per_lap_percent,
    }
    if telemetry and telemetry.tyre_temperatures:
        temps = telemetry.tyre_temperatures
        tyres_data["tyre_temps_c"] = {
            "FL": temps[0],
            "FR": temps[1],
            "RL": temps[2],
            "RR": temps[3],
        }
    return tyres_data


def _build_race_ers_context(track: TrackProfile, race_state: RaceState) -> dict | None:
    ers = race_state.ers
    if ers is None:
        return None
    common = {
        "version": ers.version,
        "store_pct": ers.store_percent,
        "deploy_mode": ers.deploy_mode,
        "recommended_action": ers.action,
        "net_last_lap_pct": ers.net_last_lap_percent,
        "hit_ceiling_last_lap": ers.hit_ceiling_last_lap,
        "delta_to_car_ahead_s": ers.delta_to_car_ahead_s,
        "in_attack_window": ers.in_attack_window,
    }
    if ers.version == "f1_25":
        return common | {
            "target_reserve_pct": ers.target_reserve_percent,
            "deploy_cap_hit_last_lap": ers.deploy_cap_hit_last_lap,
            "recent_store_trend": [
                {
                    "lap": pt.lap_number,
                    "store_pct": pt.store_percent,
                    "hit_ceiling": pt.hit_ceiling,
                    "neutralized": pt.neutralized,
                }
                for pt in ers.lap_history[-5:]
            ],
        }
    return common | {
        "min_store_last_lap_pct": ers.min_store_last_lap_percent,
        "harvested_last_lap_mj": ers.harvested_last_lap_mj,
        "deployed_last_lap_mj": ers.deployed_last_lap_mj,
        "harvest_limit_mj": ers.harvest_limit_mj,
        "clipping_now": ers.clipping_now,
        "clipping_distance_last_lap_m": ers.clipping_distance_last_lap_m,
        "clipping_corners": _clipping_corners(
            track, [*ers.last_lap_trace, *ers.live_trace]
        ),
    }


def _build_race_corners_table(
    track: TrackProfile,
    version: str,
    race_state: RaceState,
    lap_tables: LapTables | None,
    latest_driver_text: str,
) -> str:
    track_turns = load_turns().get(track.track_id, [])
    turn_info_by_name = {turn.turn: turn for turn in track_turns}
    metrics_by_name = {metric.turn: metric for metric in race_state.turn_metrics}
    driver_turns_by_name = {
        row["turn"]: row
        for row in annotate_driver_turns(
            lap_tables.turns if lap_tables else [], version
        )
    }

    ordered_names = [turn.turn for turn in track_turns] or list(metrics_by_name)
    mentioned = {
        match.group(1) or match.group(2)
        for match in TURN_MENTION.finditer(latest_driver_text)
    } & set(ordered_names)

    chosen_names: set[str] = set()
    if mentioned:
        for index, name in enumerate(ordered_names):
            if name in mentioned:
                chosen_names.update(ordered_names[max(0, index - 1) : index + 2])
    else:
        top_pace = sorted(
            race_state.turn_metrics,
            key=lambda item: item.time_loss_s or 0.0,
            reverse=True,
        )[:4]
        top_wear = sorted(
            race_state.turn_metrics,
            key=lambda item: item.wear_delta_percent or 0.0,
            reverse=True,
        )[:4]
        chosen_names.update(item.turn for item in top_pace + top_wear)

    corner_rows: list[dict] = []
    for name in ordered_names:
        if chosen_names and name not in chosen_names:
            continue
        metric = metrics_by_name.get(name)
        info = turn_info_by_name.get(name)
        driver_row = driver_turns_by_name.get(name)
        if not metric and not driver_row:
            continue
        corner_rows.append(
            {
                "turn": name,
                "type": info.type if info else "",
                "time_loss_s": metric.time_loss_s if metric else None,
                "wear_delta_pct": metric.wear_delta_percent if metric else None,
                "apex_kmh": (
                    metric.apex_speed_kmh
                    if metric and metric.apex_speed_kmh is not None
                    else (driver_row.get("apex_speed_kmh") if driver_row else None)
                ),
                "entry_feel": driver_row.get("entry_feel", "") if driver_row else "",
                "exit_feel": driver_row.get("exit_feel", "") if driver_row else "",
                "front_lock_pct": (
                    driver_row.get("front_lock_percent") if driver_row else None
                ),
                "wheel_spin_pct": (
                    driver_row.get("wheel_spin_percent") if driver_row else None
                ),
                "brake_turn_pct": (
                    driver_row.get("braking_while_turning_percent")
                    if driver_row
                    else None
                ),
            }
        )
    return write_table(corner_rows)


def build_race_context(
    track: TrackProfile,
    baseline: InterpolationBaseline,
    setup: SetupSliders,
    telemetry: TelemetrySummary | None,
    lap_tables: LapTables | None,
    race_state: RaceState,
    messages: list[ChatMessage] = (),
) -> str:
    """Build a compact, parc-ferme-safe race wall context from live RaceState and telemetry."""
    latest_driver_text = next(
        (
            message.text.lower()
            for message in reversed(messages)
            if message.role == "driver"
        ),
        "",
    )
    laps_remaining = (
        max(race_state.total_laps - race_state.current_lap, 0)
        if race_state.total_laps > 0
        else None
    )
    handling_summary = (
        {
            "slow": describe_balance(
                telemetry.balance_slow, NEUTRAL_BALANCE_DEGREES[baseline.version][0]
            ),
            "medium": describe_balance(
                telemetry.balance_medium,
                NEUTRAL_BALANCE_DEGREES[baseline.version][1],
            ),
            "fast": describe_balance(
                telemetry.balance_fast, NEUTRAL_BALANCE_DEGREES[baseline.version][2]
            ),
            "wheel_spin_pct": telemetry.wheel_spin_percent,
            "front_lock_pct": telemetry.front_lock_percent,
            "rear_lock_pct": telemetry.rear_lock_percent,
            "top_speed_kmh": telemetry.top_speed,
        }
        if telemetry
        else None
    )

    facts = {
        "game": "F1 26" if baseline.version == "f1_26" else "F1 25",
        "track": track.model_dump(include={"name", "country", "length_km"}),
        "lap": {
            "current": race_state.current_lap,
            "total": race_state.total_laps,
            "remaining": laps_remaining,
        },
        "safety_car": race_state.safety_car,
        "weather_now": race_state.weather_now,
        "rain_forecast": [
            {
                "in_min": step.time_offset_min,
                "weather": step.weather,
                "rain_pct": step.rain_percent,
                "track_temp_c": step.track_temp_c,
            }
            for step in race_state.rain_forecast
        ],
        "tyres": _build_race_tyres_context(race_state, telemetry),
        "recent_laps": [
            {
                "lap": lap.lap_number,
                "time_s": lap.time_s,
                "clean": lap.is_clean,
                "stint": lap.stint,
                "max_wear_pct": lap.max_wear_percent,
                "compound": lap.compound,
            }
            for lap in race_state.lap_history[-6:]
        ],
        "ers": _build_race_ers_context(track, race_state),
        "handling_summary": handling_summary,
        "current_mfd_and_front_wing": {
            "brake_bias": setup.brake_bias,
            "diff_on_throttle": setup.diff_on_throttle,
            "front_wing": setup.front_wing,
        },
    }
    corners_table = _build_race_corners_table(
        track, baseline.version, race_state, lap_tables, latest_driver_text
    )
    parts = {
        "Race state": json.dumps(facts, ensure_ascii=False),
        "Key corners in this race": corners_table,
    }
    return "\n\n".join(f"{title}:\n{content}" for title, content in parts.items())


def _infer_change_size(slider: str, current: float, target: float) -> str:
    """Classify an explicit target_value into small/medium/large based on real setup step sizes."""
    step = SLIDERS[slider][2]
    moved_steps = abs(target - current) / step if step else 0.0
    small_steps, medium_steps, _ = CHANGE_STEPS[slider]
    if moved_steps <= small_steps:
        return "small"
    if moved_steps <= medium_steps:
        return "medium"
    return "large"


def calculate_changes(
    changes: list[ProposedChange], setup: SetupSliders
) -> list[SliderChange]:
    """Turn target_value or sizes into values inside the game limits, and drop repeated or useless changes."""
    valid = {}
    for change in changes:
        current = getattr(setup, change.slider)
        sign = 1 if change.direction == "higher" else -1
        size = change.size
        value: float | None = None
        if change.target_value is not None:
            snapped = snap_slider(change.slider, change.target_value)
            if (snapped - current) * sign > 0:
                value = snapped
                size = _infer_change_size(change.slider, current, snapped)
        if value is None:
            value = move_slider(change.slider, current, sign, change.size)
        if value != current and change.slider not in valid:
            valid[change.slider] = SliderChange(
                slider=change.slider,
                value=value,
                size=size,
                reason=change.reason,
            )
    return list(valid.values())[:MAXIMUM_CHANGES]


def parse_answer(raw_text: str | None, answer_type: type[Answer]) -> Answer:
    """Parse Gemini JSON output defensively, stripping fences and dropping invalid slider rows."""
    cleaned = FENCE_PATTERN.sub("", (raw_text or "").strip()).strip()
    if not cleaned:
        raise ValueError("empty_response")
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start == -1 or end <= start:
            raise
        payload = json.loads(cleaned[start : end + 1])

    if answer_type is EngineerAnswer and isinstance(payload, dict):
        reply_text = str(payload.get("reply") or "").strip()
        if not reply_text:
            raise ValueError("empty_reply")
        raw_changes = payload.get("changes")
        valid_changes = []
        if isinstance(raw_changes, list):
            for item in raw_changes:
                if (
                    isinstance(item, dict)
                    and item.get("slider") in SLIDERS
                    and item.get("direction") in ("higher", "lower")
                    and item.get("size") in CHANGE_SIZES
                    and isinstance(item.get("reason"), str)
                ):
                    cleaned_item = dict(item)
                    raw_target = cleaned_item.get("target_value")
                    if raw_target is not None and not isinstance(
                        raw_target, (int, float)
                    ):
                        cleaned_item["target_value"] = None
                    valid_changes.append(cleaned_item)
        payload = {"reply": reply_text, "changes": valid_changes}
    elif answer_type is RaceEngineerAnswer and isinstance(payload, dict):
        reply_text = str(payload.get("reply") or "").strip()
        if not reply_text:
            raise ValueError("empty_reply")
        payload = {"reply": reply_text}
    return answer_type.model_validate(payload)


def _model_candidates(depth: EngineerDepth = "fast") -> list[str]:
    primary = get_model()
    ordered = (
        (get_deep_model(), primary, MID_FALLBACK_MODEL, FALLBACK_MODEL)
        if depth == "deep"
        else (primary, MID_FALLBACK_MODEL, FALLBACK_MODEL)
    )
    chain: list[str] = []
    for model in ordered:
        if model not in chain:
            chain.append(model)
    available = [model for model in chain if model not in rate_limited_models]
    return available or [chain[-1]]


def _build_config(
    instructions: str,
    answer_type: type[Answer],
    model: str,
    depth: EngineerDepth = "fast",
) -> types.GenerateContentConfig:
    if depth == "deep":
        thinking = (
            types.ThinkingConfig(thinking_level="MEDIUM")
            if model.startswith(("gemini-3", "gemini-4"))
            else None
        )
    else:
        thinking = (
            types.ThinkingConfig(thinking_level="MINIMAL")
            if model in (DEFAULT_MODEL, MID_FALLBACK_MODEL)
            else None
        )
    return types.GenerateContentConfig(
        system_instruction=instructions,
        response_mime_type="application/json",
        response_schema=answer_type,
        thinking_config=thinking,
    )


def ask_gemini(
    instructions: str,
    messages: list[ChatMessage],
    answer_type: type[Answer],
    client: genai.Client | None = None,
    depth: EngineerDepth = "fast",
) -> Answer:
    """Send a conversation to Gemini with automatic fallback across the model chain."""
    global quota_exhausted
    client = client or create_client()
    contents = [
        types.Content(
            role="user" if message.role == "driver" else "model",
            parts=[types.Part(text=message.text)],
        )
        for message in messages
    ]
    candidates = _model_candidates(depth)
    all_rate_limited = True
    for index, model in enumerate(candidates):
        config = _build_config(instructions, answer_type, model, depth)
        has_fallback = index + 1 < len(candidates)
        for attempt in range(2):
            try:
                response = client.models.generate_content(
                    model=model, contents=contents, config=config
                )
                return parse_answer(response.text, answer_type)
            except errors.APIError as error:
                if is_key_error(error):
                    raise EngineerError("invalid_key") from error
                if is_rate_limit_error(error):
                    rate_limited_models.add(model)
                    if has_fallback:
                        break
                    quota_exhausted = True
                    raise EngineerError("rate_limited") from error
                all_rate_limited = False
                if has_fallback:
                    break
                if attempt == 1:
                    raise EngineerError("failed") from error
            except (
                Exception
            ) as error:  # network problems and replies that do not match the schema
                all_rate_limited = False
                if has_fallback:
                    break
                if attempt == 1:
                    raise EngineerError("failed") from error
    if all_rate_limited:
        quota_exhausted = True
        raise EngineerError("rate_limited")
    raise EngineerError("failed")


def ask_engineer(
    messages: list[ChatMessage],
    track: TrackProfile,
    baseline: InterpolationBaseline,
    setup: SetupSliders,
    telemetry: TelemetrySummary | None,
    lap_tables: LapTables | None = None,
    client: genai.Client | None = None,
    race_state: RaceState | None = None,
    depth: EngineerDepth = "fast",
) -> EngineerReply:
    if race_state is not None:
        instructions = (
            f"{build_race_instructions(baseline.version)}\n\n"
            f"{build_race_context(track, baseline, setup, telemetry, lap_tables, race_state, messages)}"
        )
        race_reply = ask_gemini(
            instructions, messages, RaceEngineerAnswer, client, depth="fast"
        )
        return EngineerReply(reply=race_reply.reply, changes=[])

    instructions = f"{INSTRUCTIONS}\n\n{build_context(track, baseline, setup, telemetry, lap_tables, messages)}"
    reply = ask_gemini(instructions, messages, EngineerAnswer, client, depth=depth)
    changes = calculate_changes(reply.changes, setup)
    if reply.changes and not changes:
        blocked = ", ".join(dict.fromkeys(change.slider for change in reply.changes))
        retry_messages = [
            *messages,
            ChatMessage(role="engineer", text=reply.reply),
            ChatMessage(
                role="driver",
                text=(
                    f"Those sliders ({blocked}) are already at their min/max limit. "
                    "Reply again using other sliders that still have room to move."
                ),
            ),
        ]
        reply = ask_gemini(
            instructions, retry_messages, EngineerAnswer, client, depth=depth
        )
        changes = calculate_changes(reply.changes, setup)
    return EngineerReply(reply=reply.reply, changes=changes)
