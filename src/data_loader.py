"""Load the CSV files. Each game version has its own setups file and they are never mixed."""

import csv
import json
import sys
from functools import cache
from pathlib import Path
from typing import get_args

from src.models import (
    TRACK_ATTRIBUTES,
    CarSetup,
    GameVersion,
    SavedSetup,
    TrackProfile,
    TrackSegment,
    TrackTurn,
)

BUNDLE_FOLDER = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
APP_FOLDER = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else BUNDLE_FOLDER
)
DATA_FOLDER = BUNDLE_FOLDER / "data"
USER_DATA_FOLDER = APP_FOLDER / "data"
MY_TRACKS_FILE = USER_DATA_FOLDER / "my_tracks.json"
MY_SETUPS_FILE = USER_DATA_FOLDER / "my_setups.json"
MOD_TRACK_LENGTHS_FILE = USER_DATA_FOLDER / "mod_track_lengths.json"


def read_rows(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as csv_file:
        return list(csv.DictReader(csv_file))


def load_tracks(path: Path = DATA_FOLDER / "tracks.csv") -> dict[str, TrackProfile]:
    tracks = {}
    for row in read_rows(path):
        attributes = {
            attribute: float(row[attribute]) for attribute in TRACK_ATTRIBUTES
        }
        row["reference_tracks"] = row["reference_tracks"].split()
        tracks[row["track_id"]] = TrackProfile(**row, attributes=attributes)
    return tracks


def load_my_tracks() -> dict[str, TrackProfile]:
    """Return the tracks the driver added with "Other"."""
    if not MY_TRACKS_FILE.exists():
        return {}
    saved = json.loads(MY_TRACKS_FILE.read_text(encoding="utf-8"))
    return {track["track_id"]: TrackProfile(**track) for track in saved}


def save_my_track(track: TrackProfile) -> None:
    """Add a track, or replace it when it already exists."""
    saved = load_my_tracks() | {track.track_id: track}
    content = json.dumps(
        [entry.model_dump() for entry in saved.values()], ensure_ascii=False, indent=2
    )
    MY_TRACKS_FILE.parent.mkdir(parents=True, exist_ok=True)
    MY_TRACKS_FILE.write_text(content, encoding="utf-8")


def load_my_setups() -> list[SavedSetup]:
    """Return the named setups saved by the driver."""
    if not MY_SETUPS_FILE.exists():
        return []
    saved = json.loads(MY_SETUPS_FILE.read_text(encoding="utf-8"))
    return [SavedSetup(**entry) for entry in saved]


def save_my_setup(entry: SavedSetup) -> SavedSetup:
    """Save a named setup, replacing any existing entry with the same id."""
    saved = [
        existing for existing in load_my_setups() if existing.setup_id != entry.setup_id
    ] + [entry]
    content = json.dumps(
        [item.model_dump() for item in saved], ensure_ascii=False, indent=2
    )
    MY_SETUPS_FILE.parent.mkdir(parents=True, exist_ok=True)
    MY_SETUPS_FILE.write_text(content, encoding="utf-8")
    return entry


def delete_my_setup(setup_id: str) -> bool:
    """Remove a saved setup by id. Returns True if it existed."""
    current = load_my_setups()
    remaining = [entry for entry in current if entry.setup_id != setup_id]
    if len(remaining) == len(current):
        return False
    content = json.dumps(
        [item.model_dump() for item in remaining], ensure_ascii=False, indent=2
    )
    MY_SETUPS_FILE.write_text(content, encoding="utf-8")
    return True


def load_all_tracks() -> dict[str, TrackProfile]:
    return load_tracks() | load_my_tracks()


def load_mod_track_lengths() -> dict[str, str]:
    """Return learned in-game mod track signatures ('game_id:length' or 'length') -> track_id."""
    if not MOD_TRACK_LENGTHS_FILE.exists():
        return {}
    try:
        raw = json.loads(MOD_TRACK_LENGTHS_FILE.read_text(encoding="utf-8"))
        return {str(k): str(v) for k, v in raw.items()} if isinstance(raw, dict) else {}
    except Exception:
        return {}


def save_mod_track_lengths(entries: dict[str, str]) -> dict[str, str]:
    """Merge and persist learned in-game mod track lengths."""
    saved = load_mod_track_lengths() | entries
    MOD_TRACK_LENGTHS_FILE.parent.mkdir(parents=True, exist_ok=True)
    MOD_TRACK_LENGTHS_FILE.write_text(
        json.dumps(saved, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return saved


@cache
def load_turns() -> dict[str, list[TrackTurn]]:
    """Return the turns of every track that has them."""
    return {
        path.parent.name: [TrackTurn(**row) for row in read_rows(path)]
        for path in sorted((DATA_FOLDER / "tracks").glob("*/turns.csv"))
    }


@cache
def load_segments() -> dict[str, list[TrackSegment]]:
    """Return the stretches between turns of every track that has them."""
    return {
        path.parent.name: [TrackSegment(**row) for row in read_rows(path)]
        for path in sorted((DATA_FOLDER / "tracks").glob("*/segments.csv"))
    }


@cache
def load_track_outlines() -> dict[str, list[tuple[float, float]]]:
    """Return the outline points of every provided track."""
    return json.loads((DATA_FOLDER / "track_outlines.json").read_text(encoding="utf-8"))


@cache
def load_setups(version: GameVersion) -> list[CarSetup]:
    if version not in get_args(GameVersion):
        raise ValueError(f"Unknown game version: {version}")
    setups = []
    for row in read_rows(DATA_FOLDER / f"setups_{version}.csv"):
        row["lap_time_sec"] = row["lap_time_sec"] or None
        setups.append(CarSetup(**row))
    return setups
