import { useEffect, useState } from "react";
import type { LapTrace } from "../api";
import { formatLap } from "../format";

const STEP_MILLISECONDS = 100; // the car glides between two steps, like it does live
const SPEEDS = [1, 2, 4];

export type ReplayLap = { number: number; trace: LapTrace };

/** The point of the lap at a moment, found by halves because the times only go up. */
function pointAt(trace: LapTrace, seconds: number): number {
  let [low, high] = [0, trace.time.length - 1];
  while (low < high) {
    const middle = Math.ceil((low + high) / 2);
    if (trace.time[middle] <= seconds) low = middle;
    else high = middle - 1;
  }
  return low;
}

type Props = { lap: ReplayLap; point: number; onPoint: (point: number) => void; onClose: () => void };

/** Plays a finished lap: the controls and what the driver was doing. The car moves on the track. */
export function Replay({ lap, point, onPoint, onClose }: Props) {
  const { trace, number } = lap;
  const end = trace.time.length - 1;
  const [seconds, setSeconds] = useState(0);
  const [playing, setPlaying] = useState(true);
  const [speed, setSpeed] = useState(1);
  const finished = seconds >= trace.time[end];

  useEffect(() => {
    if (!playing || finished) return;
    const timer = setInterval(
      () => setSeconds((current) => Math.min(current + (speed * STEP_MILLISECONDS) / 1000, trace.time[end])),
      STEP_MILLISECONDS,
    );
    return () => clearInterval(timer);
  }, [playing, finished, speed, trace, end]);

  useEffect(() => onPoint(pointAt(trace, seconds)), [trace, seconds, onPoint]);

  function togglePlaying() {
    if (finished) setSeconds(0);
    setPlaying(finished || !playing);
  }

  const isMoving = playing && !finished;
  return (
    <section className="replay" aria-label={`Replay of lap ${number}`}>
      <button className="replay-play" onClick={togglePlaying} aria-label={isMoving ? "Pause" : "Play"}>
        <svg viewBox="0 0 24 24" aria-hidden><path d={isMoving ? "M8 5v14M16 5v14" : "M8 5.5v13l10.5-6.5z"} data-solid={!isMoving} /></svg>
      </button>
      <div className="replay-time">
        <span>Lap {number}<b>{formatLap(seconds, 1)}</b></span>
        <input type="range" min={0} max={trace.time[end]} step={0.1} value={seconds} aria-label="Moment of the lap"
          aria-valuetext={formatLap(seconds, 1)} onChange={(event) => setSeconds(Number(event.target.value))} />
      </div>
      <p className="replay-speed"><b>{trace.speed[point]}</b> km/h<span>Gear {trace.gear[point]}</span></p>
      <div className="replay-pedals">
        <span>Throttle</span><i style={{ "--pedal": trace.throttle[point] }} data-pedal="throttle" />
        <span>Brake</span><i style={{ "--pedal": trace.brake[point] }} data-pedal="brake" />
      </div>
      <button className="replay-rate" onClick={() => setSpeed(SPEEDS[(SPEEDS.indexOf(speed) + 1) % SPEEDS.length])}
        aria-label={`Playing at ${speed} times the speed. Change it`}>{speed}x</button>
      <button className="replay-close" onClick={onClose}>Close</button>
    </section>
  );
}
