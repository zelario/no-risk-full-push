import { memo, useMemo, useRef, useState, type PointerEvent } from "react";
import type { Corner, Point, RaceTurnMetric, Turn } from "../api";
import { useSmoothProgressFrame, useTween } from "../hooks";
import { neutralOffset, type Version } from "../setup";

const CORNER_REACH = 16; // how close the pointer has to be, in outline units (the track is 100 wide)
const PAINTED_METRES = 130; // how much road shows the balance on each side of a turn
const STRONG_BALANCE = 3; // degrees with the full colour, unless the lap has a stronger turn
const STRONG_PACE_LOSS_S = 0.35; // seconds lost per corner for full colour
const STRONG_WEAR_DELTA = 0.4; // percent tyre wear per corner for full colour

/** Tracks added with "Other" have no known shape, so they get a dashed circle. */
const UNKNOWN_SHAPE: Point[] = Array.from({ length: 240 }, (_, index) => {
  const angle = (index / 240) * 2 * Math.PI;
  return [50 + 42 * Math.sin(angle), 50 - 42 * Math.cos(angle)];
});

function toPath(numbers: number[], closed = true): string {
  let path = "";
  for (let index = 0; index < numbers.length; index += 2) {
    path += `${index ? "L" : "M"}${numbers[index].toFixed(2)} ${numbers[index + 1].toFixed(2)}`;
  }
  return closed ? path + "Z" : path;
}

export function MiniOutline({ outline }: { outline: Point[] }) {
  return (
    <svg
      className="mini-outline"
      viewBox="-6 -6 112 112"
      data-unknown={!outline.length}
      aria-hidden
    >
      <path d={toPath((outline.length ? outline : UNKNOWN_SHAPE).flat())} />
    </svg>
  );
}

/** Find a free place for the number of every corner: outside the bend when it fits, and never on the road. */
function placeNumbers(outline: Point[], corners: Corner[]): Point[] {
  const at = (index: number) =>
    outline[((index % outline.length) + outline.length) % outline.length];
  const placed: Point[] = [];
  return corners.map(({ outline_index }) => {
    const [[x, y], before, after] = [
      at(outline_index),
      at(outline_index - 6),
      at(outline_index + 6),
    ];
    const outside = Math.atan2(
      y - (before[1] + after[1]) / 2,
      x - (before[0] + after[0]) / 2,
    );
    let best: Point = [0, 0];
    let lowestCost = Infinity;
    for (const distance of [6, 8, 10]) {
      for (let turn = -6; turn < 6; turn++) {
        const angle = outside + (turn * Math.PI) / 6;
        const [labelX, labelY] = [
          x + distance * Math.cos(angle),
          y + distance * Math.sin(angle),
        ];
        const toRoad = Math.min(
          ...outline.map(([roadX, roadY]) =>
            Math.hypot(roadX - labelX, roadY - labelY),
          ),
        );
        const toNumbers = Math.min(
          ...placed.map(([otherX, otherY]) =>
            Math.hypot(otherX - labelX, otherY - labelY),
          ),
        );
        const cost =
          Math.abs(turn) +
          distance +
          20 * Math.max(0, 5 - toRoad) +
          20 * Math.max(0, 7 - toNumbers);
        if (cost < lowestCost) [best, lowestCost] = [[labelX, labelY], cost];
      }
    }
    placed.push(best);
    return [best[0] - x, best[1] - y];
  });
}

type MapPaintMode = "balance" | "race";

function halfGapToNeighbour(
  corners: Corner[],
  position: number,
  outlineIndex: number,
  count: number,
  step: -1 | 1,
): number {
  const neighbour =
    corners[(position + step + corners.length) % corners.length].outline_index;
  return (((((neighbour - outlineIndex) * step) % count) + count) % count) / 2;
}

type Props = {
  version: Version;
  outline: Point[];
  corners: Corner[];
  name: string;
  carProgress: number | null;
  lengthKm: number;
  turns: Turn[]; // empty without laps of this track
  paintMode?: MapPaintMode;
  raceMetrics?: RaceTurnMetric[];
  selected: string | undefined;
  onCornerClick: ((number: string) => void) | undefined;
};

function samplePointAt(numbers: number[], index: number): Point {
  const count = numbers.length / 2;
  const wrapped = ((index % count) + count) % count;
  return [numbers[wrapped * 2], numbers[wrapped * 2 + 1]];
}

function samplePointAtProgress(numbers: number[], progress: number): Point {
  const count = numbers.length / 2;
  const exact = (((progress % 1) + 1) % 1) * count;
  const base = Math.floor(exact);
  const frac = exact - base;
  const [x0, y0] = samplePointAt(numbers, base);
  const [x1, y1] = samplePointAt(numbers, base + 1);
  return [x0 + (x1 - x0) * frac, y0 + (y1 - y0) * frac];
}

function TrackCar({
  numbers,
  carProgress,
}: {
  numbers: number[];
  carProgress: number | null;
}) {
  const circleRef = useRef<SVGCircleElement | null>(null);
  const numbersRef = useRef(numbers);
  numbersRef.current = numbers;

  useSmoothProgressFrame(carProgress, (progress) => {
    const circle = circleRef.current;
    if (!circle) return;
    const [x, y] = samplePointAtProgress(numbersRef.current, progress);
    circle.style.translate = `${x}px ${y}px`;
  });

  const [initialX, initialY] = samplePointAtProgress(numbers, carProgress ?? 0);
  return (
    <circle
      ref={circleRef}
      className="outline-car"
      data-visible={carProgress !== null}
      r={2.6}
      style={{ translate: `${initialX}px ${initialY}px` }}
    />
  );
}

/** The real shape of the circuit. It morphs into the next one, shows the car while driving,
 *  and paints balance in Time Trial or pace loss / tyre wear in Race mode. */
export const TrackOutline = memo(function TrackOutline(props: Props) {
  const {
    version,
    outline,
    corners,
    name,
    carProgress,
    lengthKm,
    turns,
    paintMode = "balance",
    raceMetrics = [],
    selected,
    onCornerClick,
  } = props;
  const [corner, setCorner] = useState<Corner | null>(null);
  const flatOutline = useMemo(
    () => (outline.length ? outline : UNKNOWN_SHAPE).flat(),
    [outline],
  );
  const numbers = useTween(flatOutline, 480);

  const { path, startX, startY, angle } = useMemo(() => {
    const [sx, sy] = samplePointAt(numbers, 0);
    const [nx, ny] = samplePointAt(numbers, 2);
    return {
      path: toPath(numbers),
      startX: sx,
      startY: sy,
      angle: (Math.atan2(ny - sy, nx - sx) * 180) / Math.PI,
    };
  }, [numbers]);

  function findCorner(event: PointerEvent<SVGSVGElement>) {
    const toOutline = event.currentTarget.getScreenCTM()!.inverse();
    const { x, y } = new DOMPoint(event.clientX, event.clientY).matrixTransform(
      toOutline,
    );
    let closest: Corner | null = null;
    let shortest = CORNER_REACH;
    for (const candidate of corners) {
      const [cornerX, cornerY] = samplePointAt(
        numbers,
        candidate.outline_index,
      );
      const distance = Math.hypot(cornerX - x, cornerY - y);
      if (distance < shortest) [closest, shortest] = [candidate, distance];
    }
    setCorner(closest);
  }

  const numberOffsets = useMemo(
    () => placeNumbers(outline, corners),
    [outline, corners],
  );

  const { paintedRoad, wearBands } = useMemo(() => {
    const count = numbers.length / 2;
    const reach = (PAINTED_METRES / (lengthKm * 1000)) * count;
    const road: {
      key: string;
      path: string;
      side: string;
      strength: number;
    }[] = [];
    const wear: { key: string; path: string; strength: number }[] = [];

    if (paintMode === "balance") {
      const strongest = Math.max(
        STRONG_BALANCE,
        ...turns.flatMap((turn) => {
          const offset = neutralOffset(turn.apex_speed_kmh, version);
          return [turn.balance_entry, turn.balance_exit].map((balance) =>
            balance === null ? 0 : Math.abs(balance - offset),
          );
        }),
      );
      for (const [position, { number, outline_index }] of corners.entries()) {
        const turn = turns.find((candidate) => candidate.turn === number);
        if (!turn) continue;
        // Stop halfway to the next turn, so two turns never paint the same road.
        const offset = neutralOffset(turn.apex_speed_kmh, version);
        for (const [phase, step] of [
          ["entry", -1],
          ["exit", 1],
        ] as const) {
          const balance = turn[`balance_${phase}`];
          if (balance === null) continue;
          const steps = Math.max(
            1,
            Math.round(
              Math.min(
                reach,
                halfGapToNeighbour(
                  corners,
                  position,
                  outline_index,
                  count,
                  step,
                ),
              ),
            ),
          );
          const points = Array.from({ length: steps + 1 }, (_, index) =>
            samplePointAt(numbers, outline_index + index * step),
          );
          const adjusted = balance - offset;
          road.push({
            key: number + phase,
            path: toPath(points.flat(), false),
            side: adjusted < 0 ? "oversteer" : "understeer",
            strength: Math.min(
              100,
              Math.round((100 * Math.abs(adjusted)) / strongest),
            ),
          });
        }
      }
    } else {
      const strongestPace = Math.max(
        STRONG_PACE_LOSS_S,
        ...raceMetrics.map((metric) => metric.time_loss_s ?? 0),
      );
      const strongestWear = Math.max(
        STRONG_WEAR_DELTA,
        ...raceMetrics.map((metric) => metric.wear_delta_percent ?? 0),
      );
      for (const [position, { number, outline_index }] of corners.entries()) {
        const metric = raceMetrics.find(
          (candidate) => candidate.turn === number,
        );
        if (!metric) continue;
        const beforeSteps = Math.max(
          1,
          Math.round(
            Math.min(
              reach,
              halfGapToNeighbour(corners, position, outline_index, count, -1),
            ),
          ),
        );
        const afterSteps = Math.max(
          1,
          Math.round(
            Math.min(
              reach,
              halfGapToNeighbour(corners, position, outline_index, count, 1),
            ),
          ),
        );
        const points = Array.from(
          { length: beforeSteps + afterSteps + 1 },
          (_, index) =>
            samplePointAt(numbers, outline_index - beforeSteps + index),
        );
        const segmentPath = toPath(points.flat(), false);

        if (metric.time_loss_s !== null && metric.time_loss_s !== undefined) {
          road.push({
            key: `${number}-pace`,
            path: segmentPath,
            side: "pace_loss",
            strength: Math.min(
              100,
              Math.round(
                (100 * Math.max(0, metric.time_loss_s)) / strongestPace,
              ),
            ),
          });
        }
        if (
          metric.wear_delta_percent !== null &&
          metric.wear_delta_percent !== undefined
        ) {
          const wearStrength = Math.min(
            100,
            Math.round(
              (100 * Math.max(0, metric.wear_delta_percent)) / strongestWear,
            ),
          );
          if (wearStrength >= 18) {
            wear.push({
              key: `${number}-wear`,
              path: segmentPath,
              strength: wearStrength,
            });
          }
        }
      }
    }
    return { paintedRoad: road, wearBands: wear };
  }, [numbers, corners, turns, paintMode, raceMetrics, lengthKm, version]);

  const hasData =
    paintMode === "balance" ? turns.length > 0 : raceMetrics.length > 0;

  return (
    <svg
      className="outline"
      viewBox="-6 -6 112 112"
      role="img"
      aria-label={`Layout of ${name}`}
      data-unknown={!outline.length}
      data-corner={corner !== null && !!onCornerClick}
      data-driven={hasData}
      onPointerMove={findCorner}
      onPointerDown={findCorner}
      onPointerLeave={() => setCorner(null)}
      onClick={() => corner && onCornerClick?.(corner.number)}
    >
      <rect className="outline-area" x={-6} y={-6} width={112} height={112} />
      {wearBands.map(({ key, path, strength }) => (
        <path
          key={key}
          className="outline-wear"
          d={path}
          style={{ "--wear-strength": `${Math.round(strength * 0.78)}%` }}
        />
      ))}
      <path className="outline-edge" d={path} />
      <path className="outline-road" d={path} />
      {paintedRoad.map(({ key, path, side, strength }) => (
        <path
          key={key}
          className="outline-balance"
          d={path}
          data-side={side}
          style={{ "--strength": `${strength}%` }}
        />
      ))}
      <rect
        className="outline-start"
        x={-0.6}
        y={-3.4}
        width={1.2}
        height={6.8}
        transform={`translate(${startX} ${startY}) rotate(${angle})`}
      />
      {corners.map(({ number, outline_index }, position) => {
        const [x, y] = samplePointAt(numbers, outline_index);
        const [outX, outY] = numberOffsets[position];
        return (
          <g
            key={number}
            className="outline-label"
            data-active={number === corner?.number}
            data-selected={number === selected}
            style={{
              "--x": `${x}px`,
              "--y": `${y}px`,
              "--out-x": outX,
              "--out-y": outY,
            }}
          >
            <rect x={-7.5} y={-5} width={15} height={10} rx={4} />
            <text y={2.3}>{number}</text>
          </g>
        );
      })}
      <TrackCar numbers={numbers} carProgress={carProgress} />
    </svg>
  );
});
