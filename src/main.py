"""Local web server: setups, race engineer, live telemetry and the built interface."""

import asyncio
import json
import uuid
from contextlib import asynccontextmanager
from typing import Literal
from urllib.parse import urlsplit

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from src.data_loader import (
    APP_FOLDER,
    BUNDLE_FOLDER,
    delete_my_setup,
    load_all_tracks,
    load_my_setups,
    load_setups,
    load_track_outlines,
    load_turns,
    save_my_setup,
    save_my_track,
)
from src.engineer import (
    ChatMessage,
    EngineerDepth,
    EngineerError,
    EngineerReply,
    KeyState,
    ask_engineer,
    check_key,
)
from src.interpolator import compute_weighted_baseline
from src.models import (
    SLIDERS,
    CarSetup,
    GameVersion,
    InterpolationBaseline,
    Mode,
    SavedSetup,
    SetupSliders,
    TrackProfile,
    Weather,
    snap_slider,
)
from src.radio import (
    AudioDevice,
    RadioBinding,
    RadioContext,
    RadioController,
    RadioSettings,
    RadioState,
    capture_next_binding,
    list_microphones,
)
from src.sessions import LapTrace, Session
from src.telemetry import TelemetryReader, start_listening
from src.track_finder import find_track

INTERFACE_FOLDER = BUNDLE_FOLDER / "src" / "frontend" / "dist"
SECONDS_BETWEEN_UPDATES = 0.033
SECONDS_WITHOUT_PACKETS = 2.0
LOCAL_HOSTS = ["localhost", "127.0.0.1"]

load_dotenv(APP_FOLDER / ".env")
tracks = load_all_tracks()
telemetry = TelemetryReader(tracks)
radio = RadioController(tracks, telemetry)
agent_suggestions: "AgentSuggestionsState | None" = None
_next_suggestion_id = 0


@asynccontextmanager
async def lifespan(_: FastAPI):
    transport = await start_listening(telemetry)
    radio.start()
    yield
    await radio.stop()
    if transport:
        transport.close()


app = FastAPI(title="No Risk, Full Push", lifespan=lifespan)
# Only answer to this PC's own names, so a web page cannot reach the app through a domain that points here.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=LOCAL_HOSTS)


class CornerMark(BaseModel):
    number: str
    outline_index: int  # its point in the outline


class TrackSummary(BaseModel):
    track_id: str
    name: str
    country: str
    is_mod: bool
    length_km: float
    is_custom: bool
    description: str
    outline: list[tuple[float, float]]  # empty for the tracks added with "Other"
    corners: list[CornerMark]


class BaselineRequest(BaseModel):
    version: GameVersion
    track_id: str
    mode: Mode
    weather: Weather


class EngineerRequest(BaselineRequest):
    setup: SetupSliders
    messages: list[ChatMessage] = Field(min_length=1, max_length=20)
    use_telemetry: bool = False
    depth: EngineerDepth = "fast"


class AgentSuggestionItem(BaseModel):
    slider: Literal[tuple(SLIDERS)]
    value: float
    reason: str = Field(default="", max_length=300)


class AgentSuggestionsRequest(BaseModel):
    version: GameVersion
    track_id: str
    changes: list[AgentSuggestionItem] = Field(default_factory=list, max_length=20)
    note: str = Field(default="", max_length=500)


class AgentSuggestionsState(BaseModel):
    suggestion_id: int
    version: GameVersion
    track_id: str
    changes: list[AgentSuggestionItem]
    note: str = ""


class OtherTrackRequest(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=20)


class SaveSetupRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    version: GameVersion
    track_id: str
    sliders: SetupSliders


class OtherTrackReply(BaseModel):
    reply: str
    track_id: str | None  # None when the agent needs to know more


class MatchModTrackRequest(BaseModel):
    track_id: str


class RadioConfigResponse(BaseModel):
    settings: RadioSettings
    state: RadioState
    devices: list[AudioDevice]


class RadioBindResponse(BaseModel):
    binding: RadioBinding | None
    settings: RadioSettings
    state: RadioState


def calculate_baseline(request: BaselineRequest) -> InterpolationBaseline:
    if request.track_id not in tracks:
        raise HTTPException(404, "unknown_track")
    return compute_weighted_baseline(
        tracks, request.track_id, request.version, request.mode, request.weather
    )


def mark_corners(track: TrackProfile, outline_points: int) -> list[CornerMark]:
    share_of_lap = outline_points / (track.length_km * 1000)
    return [
        CornerMark(
            number=turn.turn,
            outline_index=round(turn.distance_m * share_of_lap) % outline_points,
        )
        for turn in load_turns().get(track.track_id, [])
    ]


@app.get("/api/status")
def get_status() -> dict[str, str]:
    """Lets desktop.pyw recognise the app when it is already running."""
    return {"app": app.title}


@app.get("/api/engineer")
def get_engineer() -> dict[str, KeyState]:
    """Say whether the engineer can be used."""
    state = check_key()
    if state == "valid":
        radio.clear_quota_error()
    return {"key": state}


@app.get("/api/tracks")
def get_tracks() -> list[TrackSummary]:
    outlines = load_track_outlines()
    return [
        TrackSummary(
            track_id=track.track_id,
            name=track.name,
            country=track.country,
            is_mod=track.is_mod,
            length_km=track.length_km,
            is_custom=track.is_custom,
            description=track.description,
            outline=outlines.get(track.track_id, []),
            corners=mark_corners(track, len(outlines.get(track.track_id, []))),
        )
        for track in tracks.values()
    ]


@app.get("/api/setups")
def get_setups(
    version: GameVersion, track_id: str, mode: Mode, weather: Weather
) -> list[CarSetup]:
    setups = [
        setup
        for setup in load_setups(version)
        if (setup.track_id, setup.mode, setup.weather) == (track_id, mode, weather)
    ]
    return sorted(setups, key=lambda setup: setup.lap_time_sec or float("inf"))


@app.get("/api/my-setups")
def get_my_setups(version: GameVersion, track_id: str) -> list[SavedSetup]:
    return [
        entry
        for entry in load_my_setups()
        if entry.version == version and entry.track_id == track_id
    ]


@app.post("/api/my-setups")
def create_my_setup(request: SaveSetupRequest) -> SavedSetup:
    if request.track_id not in tracks:
        raise HTTPException(404, "unknown_track")
    name = request.name.strip()
    if not name:
        raise HTTPException(422, "empty_name")
    entry = SavedSetup(
        setup_id=uuid.uuid4().hex[:10],
        name=name,
        version=request.version,
        track_id=request.track_id,
        sliders=request.sliders,
    )
    return save_my_setup(entry)


@app.delete("/api/my-setups/{setup_id}")
def remove_my_setup(setup_id: str) -> dict[str, bool]:
    if not delete_my_setup(setup_id):
        raise HTTPException(404, "setup_not_found")
    return {"ok": True}


@app.post("/api/interpolate")
def interpolate(request: BaselineRequest) -> InterpolationBaseline:
    return calculate_baseline(request)


@app.post("/api/engineer")
def talk_to_engineer(request: EngineerRequest) -> EngineerReply:
    baseline = calculate_baseline(request)
    summary = (
        (telemetry.summary or telemetry.live.summary) if request.use_telemetry else None
    )
    lap_tables = (
        telemetry.measure_laps(request.track_id) if request.use_telemetry else None
    )
    race_state = telemetry.build_race_state() if request.use_telemetry else None
    try:
        reply = ask_engineer(
            request.messages,
            tracks[request.track_id],
            baseline,
            request.setup,
            summary,
            lap_tables,
            race_state=race_state,
            depth=request.depth,
        )
    except EngineerError as error:
        raise HTTPException(503, error.code) from error
    radio.record_exchange(
        request.version,
        request.track_id,
        request.mode,
        request.messages,
        reply,
        is_race=race_state is not None,
    )
    return reply


@app.post("/api/tracks/other")
def add_other_track(request: OtherTrackRequest) -> OtherTrackReply:
    try:
        reply, track = find_track(request.messages, tracks)
    except EngineerError as error:
        raise HTTPException(503, error.code) from error
    if track and track.is_custom and tracks.get(track.track_id) != track:
        save_my_track(track)
        tracks[track.track_id] = track
    return OtherTrackReply(reply=reply, track_id=track.track_id if track else None)


@app.post("/api/tracks/match")
def match_mod_track(request: MatchModTrackRequest) -> dict[str, bool]:
    """Bind the current unrecognised mod track length to the chosen track_id."""
    if request.track_id not in tracks:
        raise HTTPException(404, "unknown_track")
    return {"ok": telemetry.remember_mod_track(request.track_id)}


@app.get("/api/session")
def get_session() -> Session | None:
    """Return the complete laps of the current session and their average."""
    return telemetry.session


@app.get("/api/session/laps/{number}/trace")
def get_lap_trace(number: int) -> LapTrace:
    """Return a complete lap of the session to play it again. The first lap is 1."""
    laps = telemetry.session.laps if telemetry.session else []
    if not 1 <= number <= len(laps):
        raise HTTPException(404, "lap_not_found")
    return laps[number - 1].trace


@app.get("/api/agent/context")
def get_agent_context() -> dict:
    """Return a complete, deterministic session and telemetry snapshot."""
    version = telemetry.version or radio.context.version
    track_id = telemetry.effective_track_id() or radio.context.track_id
    mode = telemetry.mode or radio.context.mode
    weather = telemetry.weather or radio.context.weather
    setup = telemetry.setup or radio.context.setup
    track = tracks.get(track_id) if track_id else None
    session_data = None
    if telemetry.session is not None:
        session_data = {
            "version": telemetry.session.version,
            "track_id": telemetry.session.track_id,
            "session_type": telemetry.session.session_type,
            "lap_count": len(telemetry.session.laps),
            "laps": [
                {
                    "lap_number": lap.lap_number,
                    "time": lap.time,
                    "stint": lap.stint,
                    "is_clean": lap.is_clean,
                    "summary": lap.summary.model_dump() if lap.summary else None,
                }
                for lap in telemetry.session.laps
            ],
            "stint_history": telemetry.session.setup_history(setup),
            "stint_turn_deltas": telemetry.session.stint_turn_deltas(),
            "average": telemetry.session.average.model_dump(),
        }
    reference_setups: list[dict] = []
    if version and track_id:
        matches = sorted(
            (
                row
                for row in load_setups(version)
                if (row.track_id, row.mode, row.weather) == (track_id, mode, weather)
            ),
            key=lambda row: row.lap_time_sec or float("inf"),
        )[:6]
        reference_setups = [
            {
                "lap_time_display": row.lap_time_display,
                "source_name": row.source_name,
                "sliders": {name: getattr(row, name) for name in SLIDERS},
            }
            for row in matches
        ]
    race_state = telemetry.build_race_state()
    return {
        "receiving": telemetry.packet_count > 0,
        "version": version,
        "track_id": track_id,
        "mode": mode,
        "weather": weather,
        "track": (
            track.model_dump(
                include={
                    "track_id",
                    "name",
                    "country",
                    "length_km",
                    "is_mod",
                    "description",
                }
            )
            if track
            else None
        ),
        "current_setup": setup.model_dump() if setup else None,
        "session": session_data,
        "live": {
            "lap_time": telemetry.lap_time,
            "last_lap": telemetry.last_lap,
            "latest_turn": telemetry.latest_turn,
            **telemetry.live.model_dump(),
        },
        "race": race_state.model_dump() if race_state else None,
        "reference_setups": reference_setups,
        "active_suggestions": (
            agent_suggestions.model_dump() if agent_suggestions else None
        ),
    }


@app.post("/api/agent/suggestions")
def push_agent_suggestions(request: AgentSuggestionsRequest) -> AgentSuggestionsState:
    """Highlight pushed setup suggestions directly on the UI sliders."""
    global agent_suggestions, _next_suggestion_id
    if request.track_id not in tracks:
        raise HTTPException(404, "unknown_track")
    deduped: dict[str, AgentSuggestionItem] = {}
    for item in request.changes:
        deduped[item.slider] = AgentSuggestionItem(
            slider=item.slider,
            value=snap_slider(item.slider, item.value),
            reason=item.reason.strip(),
        )
    _next_suggestion_id += 1
    agent_suggestions = AgentSuggestionsState(
        suggestion_id=_next_suggestion_id,
        version=request.version,
        track_id=request.track_id,
        changes=list(deduped.values()),
        note=request.note.strip(),
    )
    return agent_suggestions


@app.delete("/api/agent/suggestions")
def clear_agent_suggestions() -> dict[str, bool]:
    """Clear active pushed setup suggestions."""
    global agent_suggestions
    agent_suggestions = None
    return {"ok": True}


@app.get("/api/radio")
def get_radio() -> RadioConfigResponse:
    return RadioConfigResponse(
        settings=radio.settings, state=radio.get_state(), devices=list_microphones()
    )


@app.put("/api/radio/settings")
def update_radio_settings(settings: RadioSettings) -> RadioConfigResponse:
    saved = radio.update_settings(settings)
    return RadioConfigResponse(
        settings=saved, state=radio.get_state(), devices=list_microphones()
    )


@app.post("/api/radio/bind")
async def bind_radio_button() -> RadioBindResponse:
    radio._binding_capture_active = True
    try:
        binding = await asyncio.to_thread(capture_next_binding)
    finally:
        radio._binding_capture_active = False
    if binding is not None:
        updated = radio.settings.model_copy(update={"binding": binding})
        radio.update_settings(updated)
    return RadioBindResponse(
        binding=binding, settings=radio.settings, state=radio.get_state()
    )


@app.post("/api/radio/context")
def update_radio_context(context: RadioContext) -> dict[str, bool]:
    telemetry.set_selected_track(context.track_id)
    radio.update_context(context)
    return {"ok": True}


@app.post("/api/radio/toggle")
async def toggle_radio_recording() -> RadioState:
    return await radio.toggle_recording()


@app.websocket("/ws/telemetry")
async def stream_telemetry(socket: WebSocket) -> None:
    # Browsers let any web page open a WebSocket, but they always say which page it is.
    origin = socket.headers.get("origin")
    if origin and urlsplit(origin).hostname not in LOCAL_HOSTS:
        await socket.close()
        return
    await socket.accept()
    clock = asyncio.get_running_loop().time
    last_count, last_packet_time, last_sent = (
        telemetry.packet_count,
        float("-inf"),
        None,
    )
    try:
        while True:
            if telemetry.packet_count != last_count:
                last_count, last_packet_time = telemetry.packet_count, clock()
            payload = telemetry.get_state(
                clock() - last_packet_time < SECONDS_WITHOUT_PACKETS
            ).model_dump()
            payload["radio"] = radio.get_state().model_dump()
            payload["agent_suggestions"] = (
                agent_suggestions.model_dump() if agent_suggestions else None
            )
            message = json.dumps(payload)
            if message != last_sent:
                await socket.send_text(message)
                last_sent = message
            await asyncio.sleep(SECONDS_BETWEEN_UPDATES)
    except (WebSocketDisconnect, RuntimeError, asyncio.CancelledError):
        return


if INTERFACE_FOLDER.exists():
    app.mount("/", StaticFiles(directory=INTERFACE_FOLDER, html=True))
