import { useState, type RefObject } from "react";
import type { Track } from "../api";
import { Flag } from "./Flag";
import { OtherTrack } from "./OtherTrack";
import { MiniOutline } from "./TrackOutline";

type Props = {
  dialog: RefObject<HTMLDialogElement | null>;
  tracks: Track[];
  selected: string;
  canAddTracks: boolean; // the engineer does it, so not without one
  onSelect: (trackId: string) => void;
  /** Loads the list again, because the track may be new, and selects it. */
  onAdded: (trackId: string) => Promise<void>;
  onQuotaExhausted?: () => void;
};

export function TrackPicker({
  dialog,
  tracks,
  selected,
  canAddTracks,
  onSelect,
  onAdded,
  onQuotaExhausted,
}: Props) {
  const [addingTrack, setAddingTrack] = useState(false);
  const groups = [
    { title: "Mods", tracks: tracks.filter((track) => track.is_mod) },
    { title: "Calendar", tracks: tracks.filter((track) => !track.is_mod) },
  ];
  const close = () => dialog.current?.close();

  return (
    <dialog
      ref={dialog}
      className="picker"
      aria-label="Choose a track"
      onClose={() => setAddingTrack(false)}
      onClick={(event) => event.target === event.currentTarget && close()}
    >
      <div className="picker-content">
        {addingTrack ? (
          <OtherTrack
            onBack={() => setAddingTrack(false)}
            onQuotaExhausted={() => {
              onQuotaExhausted?.();
              close();
            }}
            onFound={async (trackId) => {
              await onAdded(trackId);
              close();
            }}
          />
        ) : (
          groups.map((group) => (
            <section key={group.title}>
              <h2>{group.title}</h2>
              <div className="picker-grid">
                {group.tracks.map((track) => (
                  <button
                    key={track.track_id}
                    aria-pressed={track.track_id === selected}
                    onClick={() => {
                      onSelect(track.track_id);
                      close();
                    }}
                  >
                    <Flag country={track.country} />
                    <MiniOutline outline={track.outline} />
                    <span>{track.name}</span>
                  </button>
                ))}
                {group.title === "Mods" && canAddTracks && (
                  <button onClick={() => setAddingTrack(true)}>
                    <svg
                      className="mini-outline"
                      viewBox="-6 -6 112 112"
                      aria-hidden
                    >
                      <path d="M50 22v56M22 50h56" />
                    </svg>
                    <span>Other</span>
                  </button>
                )}
              </div>
            </section>
          ))
        )}
      </div>
    </dialog>
  );
}
