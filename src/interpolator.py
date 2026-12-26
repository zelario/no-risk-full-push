"""Calculate a base setup for any track from the setups of the most similar tracks.

Everything here is plain maths: the same request always gives the same setup, with no AI calls.
"""

import math

from src.data_loader import load_setups
from src.models import (
    SLIDERS, CarSetup, GameVersion, InterpolationBaseline, Mode, SetupSliders, SimilarTrack,
    TrackProfile, Weather, snap_slider,
)

# How quickly tracks stop counting as they get more different, and setups as they get slower.
# Starting values, to be tuned by feel.
SIMILARITY_DISTANCE = 5.0
COMPETITIVE_GAP_SECONDS = 0.8


def find_similar_tracks(target_id: str, available_track_ids: set[str], tracks: dict[str, TrackProfile],
                        top_k: int = 3) -> list[SimilarTrack]:
    """Return the available tracks closest to the target, most similar first."""
    target = tracks[target_id]
    candidates = []
    for track_id in available_track_ids - {target_id}:
        track = tracks[track_id]
        differences = {name: round(track.attributes[name] - value, 1) for name, value in target.attributes.items()}
        distance = math.hypot(*differences.values())
        candidates.append(SimilarTrack(
            track_id=track_id,
            name=track.name,
            similarity=math.exp(-distance / SIMILARITY_DISTANCE),
            attribute_differences=differences,
        ))
    # The track id settles ties, so the result never depends on the order of a set.
    candidates.sort(key=lambda candidate: (-candidate.similarity, candidate.track_id))
    return candidates[:top_k]


def weigh_setups(setups: list[CarSetup]) -> list[float]:
    """Give faster setups of one track more weight. The weights add up to 1."""
    lap_times = [setup.lap_time_sec for setup in setups]
    if None in lap_times:
        return [1 / len(setups)] * len(setups)
    weights = [math.exp(-(lap_time - min(lap_times)) / COMPETITIVE_GAP_SECONDS) for lap_time in lap_times]
    return [weight / sum(weights) for weight in weights]


def choose_best_setup(setups: list[CarSetup], weights: list[float]) -> CarSetup:
    """Pick one complete real setup with the highest combined weight.

    Starting from a single driven setup avoids mixing incompatible slider values from
    different setups. Ties are broken by faster lap time, then setup_id.
    """
    best, _ = max(
        zip(setups, weights),
        key=lambda pair: (pair[1], -(pair[0].lap_time_sec or float("inf")), pair[0].setup_id),
    )
    return best


def compute_weighted_baseline(tracks: dict[str, TrackProfile], target_id: str, version: GameVersion, mode: Mode,
                              weather: Weather, top_k: int = 3) -> InterpolationBaseline:
    """Return the base setup of a track, using its own setups when it has any."""
    if target_id not in tracks:
        raise ValueError(f"Unknown track: {target_id}")
    notices = []

    setups = [setup for setup in load_setups(version) if setup.mode == mode and setup.weather == weather]
    if not setups:
        setups = [setup for setup in load_setups(version) if setup.weather == weather]
        notices.append("other_modes")
    if not setups:
        raise ValueError(f"There are no {weather} setups for {version}")

    available_track_ids = {setup.track_id for setup in setups}
    if target_id in available_track_ids:
        no_differences = {name: 0.0 for name in tracks[target_id].attributes}
        donors = [SimilarTrack(track_id=target_id, name=tracks[target_id].name, similarity=1.0,
                               attribute_differences=no_differences)]
    else:
        # Mod tracks and added tracks come with a list of references. Without a list, search all tracks.
        reference_track_ids = available_track_ids & set(tracks[target_id].reference_tracks)
        donors = find_similar_tracks(target_id, reference_track_ids or available_track_ids, tracks, top_k)
        notices.append("reference_tracks")

    donor_setups, weights = [], []
    for donor in donors:
        track_setups = [setup for setup in setups if setup.track_id == donor.track_id]
        donor_setups.extend(track_setups)
        weights.extend(donor.similarity * weight for weight in weigh_setups(track_setups))

    chosen = choose_best_setup(donor_setups, weights)
    sliders = {slider: snap_slider(slider, getattr(chosen, slider)) for slider in SLIDERS}
    return InterpolationBaseline(
        version=version, track_id=target_id, mode=mode, weather=weather, sliders=SetupSliders(**sliders),
        donor_tracks=donors, donor_setup_ids=[setup.setup_id for setup in donor_setups], notices=notices,
    )
