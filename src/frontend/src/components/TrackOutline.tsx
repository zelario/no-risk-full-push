import { useMemo, useState, type PointerEvent } from "react";
import type { Corner, Point, Turn } from "../api";
import { useTween } from "../hooks";
import { neutralOffset, type Version } from "../setup";

const CORNER_REACH = 16; // how close the pointer has to be, in outline units (the track is 100 wide)
const PAINTED_METRES = 130; // how much road shows the balance on each side of a turn
const STRONG_BALANCE = 3; // degrees with the full colour, unless the lap has a stronger turn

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
    <svg className="mini-outline" viewBox="-6 -6 112 112" data-unknown={!outline.length} aria-hidden>
      <path d={toPath((outline.length ? outline : UNKNOWN_SHAPE).flat())} />
    </svg>
  );
}

/** Find a free place for the number of every corner: outside the bend when it fits, and never on the road. */
function placeNumbers(outline: Point[], corners: Corner[]): Point[] {
  const at = (index: number) => outline[((index % outline.length) + outline.length) % outline.length];
  const placed: Point[] = [];
  return corners.map(({ outline_index }) => {
    const [[x, y], before, after] = [at(outline_index), at(outline_index - 6), at(outline_index + 6)];
    const outside = Math.atan2(y - (before[1] + after[1]) / 2, x - (before[0] + after[0]) / 2);
    let best: Point = [0, 0];
    let lowestCost = Infinity;
    for (const distance of [6, 8, 10]) {
      for (let turn = -6; turn < 6; turn++) {
        const angle = outside + (turn * Math.PI) / 6;
        const [labelX, labelY] = [x + distance * Math.cos(angle), y + distance * Math.sin(angle)];
        const toRoad = Math.min(...outline.map(([roadX, roadY]) => Math.hypot(roadX - labelX, roadY - labelY)));
        const toNumbers = Math.min(...placed.map(([otherX, otherY]) => Math.hypot(otherX - labelX, otherY - labelY)));
        const cost = Math.abs(turn) + distance + 20 * Math.max(0, 5 - toRoad) + 20 * Math.max(0, 7 - toNumbers);
        if (cost < lowestCost) [best, lowestCost] = [[labelX, labelY], cost];
      }
    }
    placed.push(best);
    return [best[0] - x, best[1] - y];
  });
}

type Props = {
  version: Version;
  outline: Point[];
  corners: Corner[];
  name: string;
  carProgress: number | null;
  lengthKm: number;
  turns: Turn[]; // empty without laps of this track
  selected: string | undefined;
  onCornerClick: ((number: string) => void) | undefined;
};

/** The real shape of the circuit. It morphs into the next one, shows the car while driving,
 *  and paints how the car behaved before and after the slowest point of every turn. */
export function TrackOutline(props: Props) {
  const { version, outline, corners, name, carProgress, lengthKm, turns, selected, onCornerClick } = props;
  const [corner, setCorner] = useState<Corner | null>(null);
  const numbers = useTween((outline.length ? outline : UNKNOWN_SHAPE).flat(), 480);
  const path = toPath(numbers);
  const count = numbers.length / 2;
  const pointAt = (index: number): Point => {
    const wrapped = ((index % count) + count) % count;
    return [numbers[wrapped * 2], numbers[wrapped * 2 + 1]];
  };

  const [startX, startY] = pointAt(0);
  const [nextX, nextY] = pointAt(2);
  const angle = (Math.atan2(nextY - startY, nextX - startX) * 180) / Math.PI;
  const [carX, carY] = pointAt(Math.round((carProgress ?? 0) * count));

  function findCorner(event: PointerEvent<SVGSVGElement>) {
    const toOutline = event.currentTarget.getScreenCTM()!.inverse();
    const { x, y } = new DOMPoint(event.clientX, event.clientY).matrixTransform(toOutline);
    let closest: Corner | null = null;
    let shortest = CORNER_REACH;
    for (const candidate of corners) {
      const [cornerX, cornerY] = pointAt(candidate.outline_index);
      const distance = Math.hypot(cornerX - x, cornerY - y);
      if (distance < shortest) [closest, shortest] = [candidate, distance];
    }
    setCorner(closest);
  }

  const numberOffsets = useMemo(() => placeNumbers(outline, corners), [outline, corners]);
  const strongest = Math.max(STRONG_BALANCE, ...turns.flatMap((turn) => {
    const offset = neutralOffset(turn.apex_speed_kmh, version);
    return [turn.balance_entry, turn.balance_exit].map((balance) => (balance === null ? 0 : Math.abs(balance - offset)));
  }));
  const reach = (PAINTED_METRES / (lengthKm * 1000)) * count;
  const paintedRoad = corners.flatMap(({ number, outline_index }, position) => {
    const turn = turns.find((candidate) => candidate.turn === number);
    if (!turn) return [];
    // Stop halfway to the next turn, so two turns never paint the same road.
    const toNeighbour = (step: number) => {
      const neighbour = corners[(position + step + corners.length) % corners.length].outline_index;
      return ((((neighbour - outline_index) * step) % count) + count) % count / 2;
    };
    const offset = neutralOffset(turn.apex_speed_kmh, version);
    return ([["entry", -1], ["exit", 1]] as const).flatMap(([phase, step]) => {
      const balance = turn[`balance_${phase}`];
      if (balance === null) return [];
      const steps = Math.max(1, Math.round(Math.min(reach, toNeighbour(step))));
      const points = Array.from({ length: steps + 1 }, (_, index) => pointAt(outline_index + index * step));
      return [{ key: number + phase, path: toPath(points.flat(), false), balance: balance - offset }];
    });
  });

  return (
    <svg className="outline" viewBox="-6 -6 112 112" role="img" aria-label={`Layout of ${name}`}
      data-unknown={!outline.length} data-corner={corner !== null && !!onCornerClick} data-driven={turns.length > 0}
      onPointerMove={findCorner} onPointerDown={findCorner} onPointerLeave={() => setCorner(null)}
      onClick={() => corner && onCornerClick?.(corner.number)}>
      <rect className="outline-area" x={-6} y={-6} width={112} height={112} />
      <path className="outline-edge" d={path} />
      <path className="outline-road" d={path} />
      {paintedRoad.map(({ key, path, balance }) => (
        <path key={key} className="outline-balance" d={path} data-side={balance < 0 ? "oversteer" : "understeer"}
          style={{ "--strength": `${Math.round((100 * Math.abs(balance)) / strongest)}%` }} />
      ))}
      <rect className="outline-start" x={-0.6} y={-3.4} width={1.2} height={6.8}
        transform={`translate(${startX} ${startY}) rotate(${angle})`} />
      {corners.map(({ number, outline_index }, position) => {
        const [x, y] = pointAt(outline_index);
        const [outX, outY] = numberOffsets[position];
        return (
          <g key={number} className="outline-label" data-active={number === corner?.number}
            data-selected={number === selected}
            style={{ "--x": `${x}px`, "--y": `${y}px`, "--out-x": outX, "--out-y": outY }}>
            <rect x={-7.5} y={-5} width={15} height={10} rx={4} />
            <text y={2.3}>{number}</text>
          </g>
        );
      })}
      <circle className="outline-car" data-visible={carProgress !== null} r={2.6}
        style={{ translate: `${carX}px ${carY}px` }} />
    </svg>
  );
}
