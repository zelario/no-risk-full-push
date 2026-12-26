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
    SLIDERS,
    InterpolationBaseline,
    SetupSliders,
    TrackProfile,
    move_slider,
)
from src.sessions import TelemetrySummary
from src.telemetry import LapTables

DEFAULT_MODEL = "gemini-3.8-flash"
FALLBACK_MODEL = "gemini-3.5-flash-lite"
TIMEOUT_MILLISECONDS = 60_000
KEY_CHECK_MILLISECONDS = 5_000
KeyState = Literal["valid", "missing", "invalid", "unverified", "quota_exhausted"]
MAXIMUM_CHANGES = 4
MAX_AUTO_TURNS = 5
FENCE_PATTERN = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
quota_exhausted = False
primary_rate_limited = False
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
Always answer in English, whatever language the driver uses, in at most four short sentences, without em dashes.
Use the names the game shows when you mention a slider, never the field names.

Rules:
- Base every change on the tuning guide, the current setup, the setups of the reference tracks and
  the telemetry, when there is any. Never use knowledge from another game version.
- Propose at most {MAXIMUM_CHANGES} changes, the most effective first. Propose none when the
  driver only asks a question or when the cause is not the setup (driving, battery, tyres).
- For each change give the direction (higher or lower number on the slider), the size and one short reason that
  also says why that size. The app turns the size into steps, using how much real setups differ, and shows them
  next to the slider. You do not know the final number, so never mention steps or values in the reply.
  Remember that a camber closer to zero is a higher number.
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
  - Always check `entry_feel`, `exit_feel`, and `telemetry_summary_feel` BEFORE believing the driver. If the
    telemetry shows understeer while the driver says oversteer (or vice versa), explicitly tell the driver the
    telemetry shows the opposite and do NOT propose setup changes for what they misdescribed.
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
- Check earlier setups tried in this session (lap times, top_speed, balance, locking, wheel_spin) so you see what
  worked and do not repeat or contradict changes the driver already tested.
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


class EngineerError(Exception):
    """code is one of: missing_key, invalid_key, rate_limited, failed."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class ChatMessage(BaseModel):
    role: Literal["driver", "engineer"]
    text: str = Field(max_length=2000)


class ProposedChange(BaseModel):
    """What the agent decides. The code turns it into a slider value."""

    slider: Literal[tuple(SLIDERS)]
    direction: Literal["higher", "lower"]
    size: Literal[CHANGE_SIZES]
    reason: str


class EngineerAnswer(BaseModel):
    reply: str
    changes: list[ProposedChange]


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
    global quota_exhausted, primary_rate_limited
    quota_exhausted = False
    primary_rate_limited = False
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
                    if has_fallback:
                        primary_rate_limited = True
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
            return (max(deviations) if deviations else 0.0) + lost_by_turn.get(
                row["turn"], 0
            ) * 5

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
        "telemetry_notes": (
            "balance is raw front minus rear slip angle in degrees. For this game version, a neutral car sits "
            f"around +{NEUTRAL_BALANCE_DEGREES[baseline.version][0]} deg in slow corners, "
            f"+{NEUTRAL_BALANCE_DEGREES[baseline.version][1]} deg in medium corners, and "
            f"+{NEUTRAL_BALANCE_DEGREES[baseline.version][2]} deg in fast corners; judge understeer (above neutral) "
            "and oversteer (below neutral) relative to those neutral points. "
            "In the turn table, balance_entry is before the apex and balance_exit after it. "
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
    parts["Situation"] = json.dumps(facts, ensure_ascii=False)
    return "\n\n".join(f"{title}:\n{content}" for title, content in parts.items())


def calculate_changes(
    changes: list[ProposedChange], setup: SetupSliders
) -> list[SliderChange]:
    """Turn sizes into values inside the game limits, and drop repeated or useless changes."""
    valid = {}
    for change in changes:
        current = getattr(setup, change.slider)
        value = move_slider(
            change.slider,
            current,
            1 if change.direction == "higher" else -1,
            change.size,
        )
        if value != current and change.slider not in valid:
            valid[change.slider] = SliderChange(
                slider=change.slider,
                value=value,
                size=change.size,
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
                    valid_changes.append(item)
        payload = {"reply": reply_text, "changes": valid_changes}
    return answer_type.model_validate(payload)


def _model_candidates() -> list[str]:
    primary = get_model()
    if primary == FALLBACK_MODEL:
        return [primary]
    if primary_rate_limited:
        return [FALLBACK_MODEL]
    return [primary, FALLBACK_MODEL]


def _build_config(
    instructions: str, answer_type: type[Answer], model: str
) -> types.GenerateContentConfig:
    thinking = (
        types.ThinkingConfig(thinking_level="LOW")
        if model == "gemini-3.8-flash"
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
) -> Answer:
    """Send a conversation to Gemini with automatic fallback from primary to flash-lite."""
    global quota_exhausted, primary_rate_limited
    client = client or create_client()
    contents = [
        types.Content(
            role="user" if message.role == "driver" else "model",
            parts=[types.Part(text=message.text)],
        )
        for message in messages
    ]
    candidates = _model_candidates()
    all_rate_limited = True
    for index, model in enumerate(candidates):
        config = _build_config(instructions, answer_type, model)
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
                    if has_fallback:
                        primary_rate_limited = True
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
) -> EngineerReply:
    instructions = f"{INSTRUCTIONS}\n\n{build_context(track, baseline, setup, telemetry, lap_tables, messages)}"
    reply = ask_gemini(instructions, messages, EngineerAnswer, client)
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
        reply = ask_gemini(instructions, retry_messages, EngineerAnswer, client)
        changes = calculate_changes(reply.changes, setup)
    return EngineerReply(reply=reply.reply, changes=changes)
