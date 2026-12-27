import { memo, useEffect, useState } from "react";
import type {
  RaceLapPoint,
  RaceState,
  RaceTurnMetric,
  Telemetry,
  Track,
} from "../api";
import { formatLap } from "../format";
import type { Version } from "../setup";
import { BatteryCard } from "./BatteryCard";
import { InfoTip } from "./InfoTip";
import { TrackOutline } from "./TrackOutline";

const WEATHER_LABELS: Record<string, string> = {
  clear: "Clear",
  light_cloud: "Light cloud",
  overcast: "Overcast",
  light_rain: "Light rain",
  heavy_rain: "Heavy rain",
  storm: "Storm",
};

const COMPOUND_LABELS: Record<string, string> = {
  soft: "Soft",
  medium: "Medium",
  hard: "Hard",
  inter: "Inter",
  wet: "Wet",
  super_soft: "Soft",
  unknown: "Tyres",
};

const SAFETY_CAR_LABELS = {
  none: "",
  sc: "Safety Car",
  vsc: "VSC",
  formation: "Formation",
  red_flag: "Red Flag",
} as const;

const LapChart = memo(
  function LapChart({
    laps,
    totalLaps,
  }: {
    laps: RaceLapPoint[];
    totalLaps: number;
  }) {
    if (laps.length === 0 && totalLaps <= 0) {
      return (
        <div className="race-chart-empty">
          Complete at least 1 race lap to plot lap times.
        </div>
      );
    }

    const width = 760;
    const height = 175;
    const pad = { top: 14, right: 18, bottom: 24, left: 56 };
    const plotW = width - pad.left - pad.right;
    const plotH = height - pad.top - pad.bottom;

    const minLap = 1;
    const maxRecorded = laps.length
      ? Math.max(...laps.map((lap) => lap.lap_number))
      : 1;
    const maxLap = Math.max(
      2,
      totalLaps > 0 ? Math.max(totalLaps, maxRecorded) : maxRecorded,
    );

    // Scale Y-axis from clean laps so slow SC/VSC/pit/standing-start laps never squash racing pace.
    const cleanLaps = laps.filter((lap) => lap.is_clean);
    const hasLaps = laps.length > 0;
    const scaleTimes = (cleanLaps.length > 0 ? cleanLaps : laps).map(
      (lap) => lap.time_s,
    );
    const rawMin = hasLaps ? Math.min(...scaleTimes) : 80;
    const rawMax = hasLaps ? Math.max(...scaleTimes) : 90;
    const span = Math.max(1.2, rawMax - rawMin);
    const minTime = rawMin - span * 0.14;
    const maxTime = rawMax + span * 0.14;

    const xOf = (lapNum: number) =>
      pad.left + ((lapNum - minLap) / Math.max(1, maxLap - minLap)) * plotW;
    const yOf = (timeS: number) =>
      pad.top + ((maxTime - timeS) / Math.max(0.1, maxTime - minTime)) * plotH;
    const clampedYOf = (timeS: number) =>
      Math.min(height - pad.bottom - 4, Math.max(pad.top + 4, yOf(timeS)));

    const actualPath = cleanLaps
      .map((lap, index) => {
        const startsNewStint =
          index === 0 || cleanLaps[index - 1].stint !== lap.stint;
        return `${startsNewStint ? "M" : "L"}${xOf(lap.lap_number).toFixed(1)} ${yOf(lap.time_s).toFixed(1)}`;
      })
      .join(" ");

    const yTicks = [0, 0.5, 1].map(
      (share) => minTime + (maxTime - minTime) * share,
    );
    const lapSpan = maxLap - minLap;
    const step = lapSpan <= 8 ? 1 : lapSpan <= 18 ? 2 : lapSpan <= 36 ? 5 : 10;
    const xTicks: number[] = [minLap];
    const firstTick =
      step === 1 ? minLap + 1 : Math.ceil((minLap + 1) / step) * step;
    const minEdgeGap = Math.max(1, Math.round(step * 0.45));
    for (let lapNum = firstTick; lapNum < maxLap; lapNum += step) {
      if (lapNum - minLap >= minEdgeGap && maxLap - lapNum >= minEdgeGap) {
        xTicks.push(lapNum);
      }
    }
    xTicks.push(maxLap);

    return (
      <svg
        className="race-chart"
        viewBox={`0 0 ${width} ${height}`}
        preserveAspectRatio="xMidYMid meet"
        role="img"
        aria-label="Race lap times"
      >
        {yTicks.map((value) => {
          const y = yOf(value);
          return (
            <g key={value}>
              <line
                className="chart-grid"
                x1={pad.left}
                y1={y}
                x2={width - pad.right}
                y2={y}
              />
              {hasLaps && (
                <text
                  className="chart-axis"
                  x={pad.left - 8}
                  y={y + 4}
                  textAnchor="end"
                >
                  {formatLap(value, 1)}
                </text>
              )}
            </g>
          );
        })}
        {xTicks.map((lapNum) => (
          <text
            key={lapNum}
            className="chart-axis"
            x={xOf(lapNum)}
            y={height - 5}
            textAnchor="middle"
          >
            L{lapNum}
          </text>
        ))}
        {actualPath && <path className="chart-actual" d={actualPath} />}
        {laps.map((lap) => {
          const rawY = yOf(lap.time_s);
          const cy = lap.is_clean ? rawY : clampedYOf(lap.time_s);
          const isClamped = !lap.is_clean && rawY !== cy;
          return (
            <circle
              key={`${lap.stint}-${lap.lap_number}`}
              className={lap.is_clean ? "chart-dot" : "chart-dot-dirty"}
              data-clamped={isClamped}
              cx={xOf(lap.lap_number)}
              cy={cy}
              r={lap.is_clean ? 3.5 : 3}
            >
              <title>
                Lap {lap.lap_number}: {formatLap(lap.time_s)}
                {!lap.is_clean ? " (start/SC/pit)" : ""}
                {lap.max_wear_percent !== null
                  ? ` (${lap.max_wear_percent}% wear)`
                  : ""}
              </title>
            </circle>
          );
        })}
      </svg>
    );
  },
  (prev, next) =>
    prev.totalLaps === next.totalLaps &&
    JSON.stringify(prev.laps) === JSON.stringify(next.laps),
);

type Props = {
  version: Version;
  track: Track;
  telemetry: Telemetry | null;
  sameTrack: boolean;
  onAskTurn?: (turn: string) => void;
};

export function RacePanel({
  version,
  track,
  telemetry,
  sameTrack,
  onAskTurn,
}: Props) {
  const [selectedTurn, setSelectedTurn] = useState<string | null>(null);

  useEffect(() => {
    setSelectedTurn(null);
  }, [track.track_id]);

  const race: RaceState | null =
    sameTrack && telemetry?.race ? telemetry.race : null;
  const ers = race?.ers ?? null;
  const tyres = race?.tyres ?? null;
  const forecast = race?.rain_forecast ?? [];
  const metrics = race?.turn_metrics ?? [];

  const topPaceLoss: RaceTurnMetric[] = [...metrics]
    .filter((item) => item.time_loss_s !== null)
    .sort((a, b) => (b.time_loss_s ?? 0) - (a.time_loss_s ?? 0))
    .slice(0, 3);

  const topTyreWear: RaceTurnMetric[] = [...metrics]
    .filter((item) => item.wear_delta_percent !== null)
    .sort((a, b) => (b.wear_delta_percent ?? 0) - (a.wear_delta_percent ?? 0))
    .slice(0, 3);

  const selectedMetric =
    metrics.find((item) => item.turn === selectedTurn) ?? null;

  const maxRain = forecast.length
    ? Math.max(...forecast.map((step) => step.rain_percent))
    : 0;

  return (
    <div className="race-main">
      <div className="race-top">
        <section
          className="panel race-map-panel"
          aria-labelledby="race-map-title"
        >
          <div className="race-map-top">
            <h2 id="race-map-title">
              {race && race.current_lap > 0
                ? race.total_laps > 0
                  ? `Lap ${race.current_lap} of ${race.total_laps}`
                  : `Lap ${race.current_lap}`
                : track.name}
            </h2>
            <div className="race-map-meta">
              {selectedMetric && (
                <div className="race-selected-chip">
                  <span>
                    <b>T{selectedMetric.turn}</b>
                    {selectedMetric.time_loss_s !== null
                      ? ` +${selectedMetric.time_loss_s.toFixed(2)}s`
                      : ""}
                    {selectedMetric.wear_delta_percent !== null
                      ? ` · ${selectedMetric.wear_delta_percent.toFixed(2)}%`
                      : ""}
                  </span>
                  {onAskTurn && (
                    <button
                      type="button"
                      className="turn-ask-inline"
                      onClick={() => onAskTurn(selectedMetric.turn)}
                    >
                      Ask
                    </button>
                  )}
                  <button
                    type="button"
                    className="chip-clear"
                    aria-label="Clear selected turn"
                    onClick={() => setSelectedTurn(null)}
                  >
                    ×
                  </button>
                </div>
              )}
              <div className="race-legends" aria-label="Map layers">
                <span className="race-legend" data-layer="pace_loss">
                  <i aria-hidden />
                  Pace loss
                </span>
                <span className="race-legend" data-layer="tyre_wear">
                  <i aria-hidden />
                  Tyre wear
                </span>
              </div>
            </div>
          </div>

          <div className="race-outline-wrap">
            <TrackOutline
              version={version}
              outline={track.outline}
              corners={track.corners}
              name={track.name}
              lengthKm={track.length_km}
              turns={[]}
              paintMode="race"
              raceMetrics={metrics}
              selected={selectedMetric?.turn}
              onCornerClick={metrics.length > 0 ? setSelectedTurn : onAskTurn}
              carProgress={
                telemetry?.receiving && sameTrack
                  ? telemetry.lap_progress
                  : null
              }
            />
          </div>
        </section>

        <div className="race-side">
          <BatteryCard
            ers={ers}
            totalLaps={race?.total_laps ?? 0}
            corners={track.corners}
            outlineCount={track.outline.length}
          />

          <section
            className="panel race-corners-card"
            aria-labelledby="corners-title"
          >
            <div className="race-sub-head">
              <h2 id="corners-title">Corners</h2>
              {metrics.length === 0 && (
                <span className="race-sub-meta">Waiting for lap</span>
              )}
            </div>
            {metrics.length > 0 ? (
              <div className="corners-rows">
                <div className="corners-row">
                  <span className="overview-label">
                    <span>Pace loss</span>
                    <InfoTip
                      label="Pace loss"
                      text="Average of your last 3 clean laps minus your fastest pass in this stint."
                      align="start"
                    />
                  </span>
                  {topPaceLoss.length > 0 ? (
                    <div className="overview-chips">
                      {topPaceLoss.map((item) => (
                        <button
                          key={`p-${item.turn}`}
                          type="button"
                          className="overview-chip"
                          data-layer="pace_loss"
                          aria-pressed={selectedMetric?.turn === item.turn}
                          onClick={() =>
                            setSelectedTurn(
                              selectedMetric?.turn === item.turn
                                ? null
                                : item.turn,
                            )
                          }
                        >
                          <b>T{item.turn}</b>
                          <span>+{(item.time_loss_s ?? 0).toFixed(2)}s</span>
                        </button>
                      ))}
                    </div>
                  ) : (
                    <span className="corners-pending">After 2 clean laps</span>
                  )}
                </div>
                <div className="corners-row">
                  <span className="overview-label">
                    <span>Tyre wear</span>
                    <InfoTip
                      label="Tyre wear"
                      text="Average tyre wear lost per pass through each corner in this stint."
                      align="start"
                    />
                  </span>
                  <div className="overview-chips">
                    {topTyreWear.map((item) => (
                      <button
                        key={`w-${item.turn}`}
                        type="button"
                        className="overview-chip"
                        data-layer="tyre_wear"
                        aria-pressed={selectedMetric?.turn === item.turn}
                        onClick={() =>
                          setSelectedTurn(
                            selectedMetric?.turn === item.turn
                              ? null
                              : item.turn,
                          )
                        }
                      >
                        <b>T{item.turn}</b>
                        <span>
                          {(item.wear_delta_percent ?? 0).toFixed(2)}%
                        </span>
                      </button>
                    ))}
                  </div>
                </div>
              </div>
            ) : (
              <p className="rain-inline-empty">
                Top pace-loss and tyre-wear corners appear after your first lap.
              </p>
            )}
          </section>

          <section
            className="panel race-rain-card"
            aria-labelledby="weather-title"
          >
            <div className="race-sub-head">
              <h2 id="weather-title">Rain</h2>
              <div className="race-badges">
                {race && race.safety_car !== "none" && (
                  <span
                    className="race-pill"
                    data-tone={
                      race.safety_car === "red_flag" ? "red_flag" : "save"
                    }
                  >
                    {SAFETY_CAR_LABELS[race.safety_car]}
                  </span>
                )}
                <span className="rain-inline-status" data-wet={maxRain >= 40}>
                  {race
                    ? (WEATHER_LABELS[race.weather_now] ?? race.weather_now)
                    : "Offline"}
                </span>
              </div>
            </div>
            {forecast.length > 0 ? (
              <div className="rain-chips">
                {forecast.map((step) => (
                  <div
                    key={step.time_offset_min}
                    className="rain-chip"
                    data-wet={step.rain_percent >= 40}
                  >
                    <span>
                      {step.time_offset_min === 0
                        ? "Now"
                        : `+${step.time_offset_min}m`}
                    </span>
                    <b>{step.rain_percent}%</b>
                    <i
                      style={{ "--rain": `${step.rain_percent}%` }}
                      aria-hidden
                    />
                  </div>
                ))}
              </div>
            ) : (
              <p className="rain-inline-empty">
                Dry session, no rain expected.
              </p>
            )}
          </section>
        </div>
      </div>

      <section
        className="panel race-chart-panel"
        aria-labelledby="race-pace-title"
      >
        <div className="race-chart-head">
          <div className="race-chart-title">
            <h2 id="race-pace-title">Lap times</h2>
            {tyres && (
              <p className="race-tyre-meta">
                <b data-compound={tyres.compound}>
                  {COMPOUND_LABELS[tyres.compound] ?? tyres.compound}
                </b>
                <span>{Math.round(tyres.max_wear_percent)}% max</span>
                {tyres.wear_per_lap_percent !== null && (
                  <span>{tyres.wear_per_lap_percent.toFixed(1)}%/lap</span>
                )}
              </p>
            )}
          </div>
        </div>

        <div className="race-chart-wrap">
          <LapChart
            laps={race?.lap_history ?? []}
            totalLaps={race?.total_laps ?? 0}
          />
        </div>
      </section>
    </div>
  );
}
