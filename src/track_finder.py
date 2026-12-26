"""Add a track that is not in the app: the agent describes it and the engine does the rest.

The agent only estimates the track profile and picks reference tracks. The setup itself is
calculated by the engine, the same way as for every other track.
"""

import json
import re
import unicodedata

from google import genai
from pydantic import BaseModel, create_model

from src.engineer import ChatMessage, EngineerError, ask_gemini
from src.models import TRACK_ATTRIBUTES, TrackProfile

MAXIMUM_REFERENCES = 3

INSTRUCTIONS = """You help a driver of EA Sports F1 on PC add a mod track that is not in the app.
Always answer in English, whatever language the driver uses, in at most three short sentences, without em dashes.

- If the driver means a track in the list below, even with another name or a typo, return its track_id in
  existing_track_id and leave track empty. Exception: when the driver wants to correct a track marked
  is_custom, return the corrected track with the same name.
- If you know the circuit, return its profile in track. Use the layout F1 would use when there are several.
- If you do not know it, or several circuits fit, leave both empty and ask one short question: which one,
  or what its corners and straights are like. Never invent facts about a real circuit.
- If the driver describes an invented or unknown track, estimate the profile from the description.

How to fill in track:
- attributes: 0 to 10, on the same scale as the tracks below. They are relative to each other, so compare
  with several listed tracks before choosing each value.
- reference_tracks: the three track_ids of the most similar tracks that are not mods, for setup purposes
  (corner speeds, straights, traction, kerbs), the closest first.
- country: its usual short English name, such as "South Africa".
- description: one or two short sentences about what the track asks of the car."""

TrackAttributes = create_model("TrackAttributes", **{name: (float, ...) for name in TRACK_ATTRIBUTES})


class TrackEstimate(BaseModel):
    name: str
    country: str
    length_km: float
    corners: int
    attributes: TrackAttributes
    reference_tracks: list[str]
    description: str


class TrackAnswer(BaseModel):
    reply: str
    existing_track_id: str | None = None
    track: TrackEstimate | None = None


def create_track_id(name: str) -> str:
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return "my_" + (re.sub(r"[^a-z0-9]+", "_", plain).strip("_") or "track")


def build_profile(estimate: TrackEstimate, tracks: dict[str, TrackProfile]) -> TrackProfile:
    """Turn the estimate into a track the engine can use, keeping only valid values."""
    if not estimate.name.strip() or estimate.length_km <= 0:
        raise EngineerError("failed")
    official = [track_id for track_id in dict.fromkeys(estimate.reference_tracks)
                if track_id in tracks and not tracks[track_id].is_mod]
    attributes = {name: round(min(max(value, 0), 10), 1) for name, value in estimate.attributes.model_dump().items()}
    return TrackProfile(track_id=create_track_id(estimate.name), name=estimate.name.strip(), country=estimate.country,
                        is_mod=True, is_custom=True, length_km=estimate.length_km, corners=estimate.corners,
                        reference_tracks=official[:MAXIMUM_REFERENCES], attributes=attributes,
                        description=estimate.description)


def find_track(messages: list[ChatMessage], tracks: dict[str, TrackProfile],
               client: genai.Client | None = None) -> tuple[str, TrackProfile | None]:
    """Return the reply and the track, or None when the agent needs to know more."""
    known = [track.model_dump(include={"track_id", "name", "country", "is_mod", "is_custom", "length_km", "attributes"})
             for track in tracks.values()]
    instructions = f"{INSTRUCTIONS}\n\nTracks in the app:\n{json.dumps(known, ensure_ascii=False)}"
    answer = ask_gemini(instructions, messages, TrackAnswer, client)
    if answer.track:
        return answer.reply, build_profile(answer.track, tracks)
    return answer.reply, tracks.get(answer.existing_track_id or "")
