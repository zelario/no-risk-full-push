import { memo } from "react";
import type { Corner, ErsAdvice, ErsLapPoint, ErsTracePoint } from "../api";
import { formatSigned } from "../format";
import { InfoTip } from "./InfoTip";

const ERS_ACTION_LABELS = {
  save: "Save",
  balanced: "Balanced",
  push: "Push",
} as const;

type CornerTick = {
  label: string;
  progress: number;
};

/** Pick evenly spaced corner ticks along 0..1, prioritizing corners near any clipping zone. */
function selectCornerTicks(
  corners: Corner[],
  outlineCount: number,
  clipMidpoints: number[],
): CornerTick[] {
  if (!corners.length || outlineCount <= 0) {
    return [
      { label: "Start", progress: 0 },
      { label: "50%", progress: 0.5 },
      { label: "Finish", progress: 1 },
    ];
  }

  const all: CornerTick[] = corners
    .map((corner) => ({
      label: `T${corner.number}`,
      progress: Math.min(Math.max(corner.outline_index / outlineCount, 0), 1),
    }))
    .sort((a, b) => a.progress - b.progress);

  const minGap = 0.14;
  const picked: CornerTick[] = [];
  const fits = (progress: number) =>
    picked.every((item) => Math.abs(item.progress - progress) >= minGap);

  // First ensure corners nearest to any clipping zone are labeled.
  for (const mid of clipMidpoints) {
    let closest = all[0];
    let bestDist = Infinity;
    for (const candidate of all) {
      const dist = Math.abs(candidate.progress - mid);
      if (dist < bestDist) {
        bestDist = dist;
        closest = candidate;
      }
    }
    if (fits(closest.progress)) {
      picked.push(closest);
    }
  }

  // Always prefer the first and last corner when space allows, then fill evenly.
  if (fits(all[0].progress)) picked.push(all[0]);
  const last = all[all.length - 1];
  if (fits(last.progress)) picked.push(last);

  for (const candidate of all) {
    if (picked.length >= 7) break;
    if (fits(candidate.progress)) {
      picked.push(candidate);
    }
  }

  return picked.sort((a, b) => a.progress - b.progress);
}

function buildLapTicks(
  minLap: number,
  maxLap: number,
  maxTicks: number,
): number[] {
  const span = maxLap - minLap;
  if (span <= 0) return [minLap];
  const rawStep = Math.ceil(span / Math.max(1, maxTicks - 1));
  const niceSteps = [1, 2, 5, 10, 15, 20];
  const step = niceSteps.find((s) => s >= rawStep) ?? rawStep;
  const ticks: number[] = [minLap];
  const start = step === 1 ? minLap + 1 : Math.ceil((minLap + 1) / step) * step;
  const minEdgeGap = Math.max(1, Math.round(step * 0.45));
  for (let lapNum = start; lapNum < maxLap; lapNum += step) {
    if (lapNum - minLap >= minEdgeGap && maxLap - lapNum >= minEdgeGap) {
      ticks.push(lapNum);
    }
  }
  ticks.push(maxLap);
  return ticks;
}

function BatteryRaceTrend({
  history,
  reservePercent,
  totalLaps,
}: {
  history: ErsLapPoint[];
  reservePercent: number;
  totalLaps: number;
}) {
  const minLap = 1;
  const maxRecorded = history.length
    ? Math.max(...history.map((pt) => pt.lap_number))
    : 1;
  const maxLap = Math.max(2, totalLaps > 0 ? totalLaps : maxRecorded);
  const points = history
    .filter((pt) => pt.lap_number >= minLap && pt.lap_number <= maxLap)
    .sort((a, b) => a.lap_number - b.lap_number);

  const xFrac = (lapNum: number) =>
    (lapNum - minLap) / Math.max(1, maxLap - minLap);
  const yPct = (pct: number) => 100 - Math.min(Math.max(pct, 0), 100);

  const hasLine = points.length >= 2;
  const linePath = hasLine
    ? points
        .map(
          (pt, index) =>
            `${index ? "L" : "M"}${(xFrac(pt.lap_number) * 1000).toFixed(1)} ${yPct(pt.store_percent).toFixed(1)}`,
        )
        .join(" ")
    : "";

  const firstX = hasLine ? (xFrac(points[0].lap_number) * 1000).toFixed(1) : "";
  const lastX = hasLine
    ? (xFrac(points[points.length - 1].lap_number) * 1000).toFixed(1)
    : "";
  const areaPath = hasLine ? `${linePath} L${lastX} 100 L${firstX} 100 Z` : "";
  const anyCeiling = points.some((pt) => pt.hit_ceiling);
  const xTicks = buildLapTicks(minLap, maxLap, 5);

  return (
    <div className="ers-trace-wrap">
      <div className="ers-trace-head">
        <span>
          Battery trend (L{minLap}–L{maxLap})
        </span>
        {anyCeiling && <span className="ers-trace-clip-tag">100% cap</span>}
      </div>
      <div className="ers-chart-grid">
        <div className="ers-y-axis" aria-hidden>
          <span>100</span>
          <span>50</span>
          <span>0</span>
        </div>
        <div className="ers-plot-area">
          <svg
            className="ers-trace-svg"
            viewBox="0 0 1000 100"
            preserveAspectRatio="none"
            role="img"
            aria-label="Battery charge trend across race laps"
          >
            {[0, 50, 100].map((y) => (
              <line
                key={y}
                className="ers-trace-grid"
                x1={0}
                y1={y}
                x2={1000}
                y2={y}
                vectorEffect="non-scaling-stroke"
              />
            ))}
            {reservePercent > 0 && (
              <line
                className="ers-trace-reserve"
                x1={0}
                y1={yPct(reservePercent)}
                x2={1000}
                y2={yPct(reservePercent)}
                vectorEffect="non-scaling-stroke"
              />
            )}
            {hasLine && <path className="ers-trace-area" d={areaPath} />}
            {hasLine && (
              <path
                className="ers-trace-line"
                d={linePath}
                vectorEffect="non-scaling-stroke"
              />
            )}
          </svg>
          {points.map((pt) => (
            <span
              key={pt.lap_number}
              className="ers-trend-dot"
              data-warn={pt.hit_ceiling}
              data-neutralized={Boolean(pt.neutralized)}
              style={{
                left: `${(xFrac(pt.lap_number) * 100).toFixed(2)}%`,
                top: `${yPct(pt.store_percent).toFixed(2)}%`,
              }}
              title={`Lap ${pt.lap_number}: ${Math.round(pt.store_percent)}%${
                pt.hit_ceiling ? " (hit 100% cap)" : ""
              }${pt.neutralized ? " (SC/VSC)" : ""}`}
            />
          ))}
        </div>
        <div className="ers-x-axis" aria-hidden>
          {xTicks.map((lapNum) => {
            const frac = xFrac(lapNum);
            const align =
              frac <= 0.02 ? "start" : frac >= 0.98 ? "end" : "center";
            return (
              <span
                key={lapNum}
                className="ers-x-tick"
                data-align={align}
                style={{ left: `${(frac * 100).toFixed(2)}%` }}
              >
                L{lapNum}
              </span>
            );
          })}
        </div>
      </div>
    </div>
  );
}

function collectClipSegments(trace: ErsTracePoint[]): ErsTracePoint[][] {
  const segments: ErsTracePoint[][] = [];
  let current: ErsTracePoint[] = [];
  for (let i = 0; i < trace.length; i++) {
    if (trace[i].clipping) {
      if (current.length === 0 && i > 0) current.push(trace[i - 1]);
      current.push(trace[i]);
    } else if (current.length > 0) {
      segments.push(current);
      current = [];
    }
  }
  if (current.length > 0) segments.push(current);
  return segments;
}

function buildTracePaths(trace: ErsTracePoint[]) {
  const xOf = (progress: number) => Math.min(Math.max(progress, 0), 1) * 1000;
  const yOf = (pct: number) => 100 - Math.min(Math.max(pct, 0), 100);
  const linePath = trace
    .map(
      (pt, index) =>
        `${index ? "L" : "M"}${xOf(pt.progress).toFixed(1)} ${yOf(pt.store_percent).toFixed(1)}`,
    )
    .join(" ");
  const firstX = xOf(trace[0].progress).toFixed(1);
  const lastX = xOf(trace[trace.length - 1].progress).toFixed(1);
  const areaPath = `${linePath} L${lastX} 100 L${firstX} 100 Z`;
  return { linePath, areaPath, clips: collectClipSegments(trace) };
}

function BatteryLapProfile({
  referenceTrace,
  isAverage,
  liveTrace,
  corners,
  outlineCount,
}: {
  referenceTrace: ErsTracePoint[];
  isAverage: boolean;
  liveTrace: ErsTracePoint[];
  corners: Corner[];
  outlineCount: number;
}) {
  const hasRef = referenceTrace.length >= 2;
  const hasLive = liveTrace.length >= 2;
  if (!hasRef && !hasLive) {
    return (
      <div className="ers-trace-empty">
        Battery curve appears as you drive your first clean lap.
      </div>
    );
  }

  const xOf = (progress: number) => Math.min(Math.max(progress, 0), 1) * 1000;
  const yOf = (pct: number) => 100 - Math.min(Math.max(pct, 0), 100);

  // When both exist, draw the reference curve subtly underneath and the live lap on top.
  const primaryTrace = hasLive ? liveTrace : referenceTrace;
  const underlayTrace = hasLive && hasRef ? referenceTrace : null;
  const primary = buildTracePaths(primaryTrace);
  const reference = underlayTrace ? buildTracePaths(underlayTrace) : null;
  const allClips = [...(reference?.clips ?? []), ...primary.clips];

  const clipMidpoints = allClips.map(
    (segment) =>
      (segment[0].progress + segment[segment.length - 1].progress) / 2,
  );
  const ticks = selectCornerTicks(corners, outlineCount, clipMidpoints);
  const head = hasLive ? liveTrace[liveTrace.length - 1] : null;
  const heading =
    hasLive && hasRef
      ? isAverage
        ? "Live vs avg"
        : "Live vs last lap"
      : hasLive
        ? "Live lap profile"
        : isAverage
          ? "Avg lap profile"
          : "Last lap profile";

  return (
    <div className="ers-trace-wrap">
      <div className="ers-trace-head">
        <span>{heading}</span>
        {allClips.length > 0 && (
          <span className="ers-trace-clip-tag">Clipping zone</span>
        )}
      </div>
      <div className="ers-chart-grid">
        <div className="ers-y-axis" aria-hidden>
          <span>100</span>
          <span>50</span>
          <span>0</span>
        </div>
        <div className="ers-plot-area">
          <svg
            className="ers-trace-svg"
            viewBox="0 0 1000 100"
            preserveAspectRatio="none"
            role="img"
            aria-label="Battery charge profile by corner"
          >
            {[0, 50, 100].map((y) => (
              <line
                key={y}
                className="ers-trace-grid"
                x1={0}
                y1={y}
                x2={1000}
                y2={y}
                vectorEffect="non-scaling-stroke"
              />
            ))}
            {ticks.map((tick) => (
              <line
                key={tick.label}
                className="ers-trace-tick"
                x1={xOf(tick.progress)}
                y1={0}
                x2={xOf(tick.progress)}
                y2={100}
                vectorEffect="non-scaling-stroke"
              />
            ))}
            {reference?.clips.map((segment, index) => {
              const x1 = xOf(segment[0].progress);
              const x2 = xOf(segment[segment.length - 1].progress);
              return (
                <rect
                  key={`ref-band-${index}`}
                  className="ers-trace-clip-band ers-trace-ref-band"
                  x={x1}
                  y={0}
                  width={Math.max(14, x2 - x1)}
                  height={100}
                />
              );
            })}
            {primary.clips.map((segment, index) => {
              const x1 = xOf(segment[0].progress);
              const x2 = xOf(segment[segment.length - 1].progress);
              return (
                <rect
                  key={`band-${index}`}
                  className="ers-trace-clip-band"
                  x={x1}
                  y={0}
                  width={Math.max(14, x2 - x1)}
                  height={100}
                />
              );
            })}
            {reference && (
              <path
                className="ers-trace-ref"
                d={reference.linePath}
                vectorEffect="non-scaling-stroke"
              />
            )}
            <path className="ers-trace-area" d={primary.areaPath} />
            <path
              className="ers-trace-line"
              d={primary.linePath}
              vectorEffect="non-scaling-stroke"
            />
            {primary.clips.map((segment, index) => {
              const segPath = segment
                .map(
                  (pt, idx) =>
                    `${idx ? "L" : "M"}${xOf(pt.progress).toFixed(1)} ${yOf(pt.store_percent).toFixed(1)}`,
                )
                .join(" ");
              return (
                <path
                  key={`clip-${index}`}
                  className="ers-trace-clip"
                  d={segPath}
                  vectorEffect="non-scaling-stroke"
                />
              );
            })}
          </svg>
          {head && (
            <span
              className="ers-live-head"
              data-clipping={head.clipping}
              style={{
                left: `${(Math.min(Math.max(head.progress, 0), 1) * 100).toFixed(2)}%`,
                top: `${yOf(head.store_percent).toFixed(2)}%`,
              }}
              aria-hidden
            />
          )}
        </div>
        <div className="ers-x-axis" aria-hidden>
          {ticks.map((tick) => {
            const align =
              tick.progress < 0.06
                ? "start"
                : tick.progress > 0.94
                  ? "end"
                  : "center";
            return (
              <span
                key={tick.label}
                className="ers-x-tick"
                data-align={align}
                style={{ left: `${(tick.progress * 100).toFixed(2)}%` }}
              >
                {tick.label}
              </span>
            );
          })}
        </div>
      </div>
    </div>
  );
}

export const BatteryCard = memo(
  function BatteryCard({
    ers,
    totalLaps = 0,
    corners = [],
    outlineCount = 0,
  }: {
    ers: ErsAdvice | null;
    totalLaps?: number;
    corners?: Corner[];
    outlineCount?: number;
  }) {
    if (!ers) {
      return (
        <section className="panel race-card" aria-labelledby="ers-title">
          <div className="race-card-head">
            <h2 id="ers-title">Battery</h2>
            <span className="race-pill" data-tone="neutral">
              Waiting
            </span>
          </div>
          <p className="race-note">
            Start a race session in the game to track ERS store and battery
            profile.
          </p>
        </section>
      );
    }

    const isF125 = ers.version === "f1_25";
    const reserveTarget = isF125 ? ers.target_reserve_percent : 0;
    const primaryStat = isF125
      ? {
          label: "Reserve target",
          value:
            ers.target_reserve_percent > 0
              ? `${Math.round(ers.target_reserve_percent)}%`
              : "Final lap",
          warning: false,
        }
      : {
          label: "Straight clipping",
          value: ers.clipping_now
            ? "Clipping now"
            : ers.clipping_distance_last_lap_m > 0
              ? `${ers.clipping_distance_last_lap_m} m`
              : "None",
          warning: ers.clipping_risk,
        };

    return (
      <section className="panel race-card" aria-labelledby="ers-title">
        <div className="race-card-head">
          <h2 id="ers-title">Battery</h2>
          <span className="race-pill" data-tone={ers.action}>
            {ERS_ACTION_LABELS[ers.action]}
          </span>
        </div>

        <div className="ers-headline">
          <strong>{Math.round(ers.store_percent)}%</strong>
        </div>

        <div className="ers-bar" aria-hidden>
          <i
            style={{ "--fill": `${ers.store_percent}%` }}
            data-tone={ers.action}
          />
          {reserveTarget > 0 && (
            <b
              className="ers-reserve"
              style={{ "--reserve": `${reserveTarget}%` }}
              title={`Reserve target: ${Math.round(reserveTarget)}%`}
            />
          )}
        </div>

        {isF125 ? (
          <BatteryRaceTrend
            history={ers.lap_history}
            reservePercent={ers.target_reserve_percent}
            totalLaps={totalLaps}
          />
        ) : (
          <BatteryLapProfile
            referenceTrace={
              ers.avg_lap_trace && ers.avg_lap_trace.length >= 2
                ? ers.avg_lap_trace
                : ers.last_lap_trace
            }
            isAverage={Boolean(
              ers.avg_lap_trace && ers.avg_lap_trace.length >= 2,
            )}
            liveTrace={ers.live_trace ?? []}
            corners={corners}
            outlineCount={outlineCount}
          />
        )}

        <dl className="race-mini-stats">
          <div>
            <dt>{primaryStat.label}</dt>
            <dd data-warning={primaryStat.warning}>{primaryStat.value}</dd>
          </div>
          <div>
            <dt className="stat-with-tip">
              <span>Last lap net</span>
              <InfoTip
                label="Last lap net"
                text="Battery % change from start to finish of your last clean lap."
                align="end"
              />
            </dt>
            <dd data-warning={ers.hit_ceiling_last_lap}>
              {ers.hit_ceiling_last_lap
                ? `${formatSigned(ers.net_last_lap_percent)} · 100% cap`
                : formatSigned(ers.net_last_lap_percent)}
            </dd>
          </div>
        </dl>
      </section>
    );
  },
  (prev, next) =>
    prev.totalLaps === next.totalLaps &&
    prev.outlineCount === next.outlineCount &&
    prev.corners === next.corners &&
    JSON.stringify(prev.ers) === JSON.stringify(next.ers),
);
