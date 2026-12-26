import type {
  LapView,
  Session,
  Telemetry,
  TelemetrySummary,
  Turn,
} from "../api";
import { formatLap } from "../format";
import { NEUTRAL_BALANCE_DEGREES, neutralOffset, type Version } from "../setup";
import { Segmented } from "./Segmented";

const FULL_SCALE_DEGREES = 3;

const percent = (value: number | null) =>
  value === null ? "None" : `${Math.round(value)}%`;

function Arrow({ to }: { to: "left" | "right" }) {
  return (
    <svg viewBox="0 0 24 24" aria-hidden>
      <path d={to === "left" ? "m14 7-5 5 5 5" : "m10 7 5 5-5 5"} />
    </svg>
  );
}

/** The colours of the two ends are the ones on the track, so this is also its legend. */
function BalanceScale() {
  return (
    <div className="balance-row balance-ends">
      <span />
      <span>
        <b data-side="oversteer">Oversteer</b>
        <b data-side="understeer">Understeer</b>
      </span>
    </div>
  );
}

function BalanceRow({
  label,
  value,
  offset,
}: {
  label: string;
  value: number | null;
  offset: number;
}) {
  const adjusted = value === null ? 0 : value - offset;
  const position =
    value === null
      ? 0
      : Math.max(-1, Math.min(1, adjusted / FULL_SCALE_DEGREES));
  return (
    <div className="balance-row">
      <span>{label}</span>
      <span
        className="balance-track"
        data-empty={value === null}
        data-side={position < 0 ? "oversteer" : "understeer"}
        title={value === null ? undefined : `${value.toFixed(1)}°`}
        style={{ "--balance": position }}
      >
        <i />
      </span>
    </div>
  );
}

/** Before or after the slowest point of a turn. Some turns have no entry, because the car only accelerates. */
function PhaseRow({
  label,
  value,
  offset,
}: {
  label: string;
  value: number | null;
  offset: number;
}) {
  if (value !== null)
    return <BalanceRow label={label} value={value} offset={offset} />;
  return (
    <div className="balance-row">
      <span>{label}</span>
      <span className="balance-missing">Not enough steering to measure</span>
    </div>
  );
}

export type Shown = "lap" | "session";

type StatsProps = {
  shown: Shown;
  onShow: (shown: Shown) => void;
  telemetry: Telemetry;
  laps: Session["laps"];
  lapNumber: number; // the one after the finished laps is the lap being driven
  onLap: (lapNumber: number) => void;
  summary: TelemetrySummary | null;
};

export function LapStats({
  shown,
  onShow,
  telemetry,
  laps,
  lapNumber,
  onLap,
  summary,
}: StatsProps) {
  const isLive = lapNumber > laps.length;
  const times =
    shown === "session"
      ? (summary?.lap_times ?? [])
      : laps.map((lap) => lap.time);
  const best = times.length ? formatLap(Math.min(...times)) : "None yet";
  const count = `${times.length} ${times.length === 1 ? "lap" : "laps"}`;

  return (
    <div className="lap-top">
      <dl className="lap-stats">
        {shown === "lap" ? (
          <>
            <div className="lap-choice">
              <dt>
                <button
                  aria-label="Previous lap"
                  disabled={lapNumber === 1}
                  onClick={() => onLap(lapNumber - 1)}
                >
                  <Arrow to="left" />
                </button>
                <span>Lap {lapNumber}</span>
                <button
                  aria-label="Next lap"
                  disabled={isLive}
                  onClick={() => onLap(lapNumber + 1)}
                >
                  <Arrow to="right" />
                </button>
              </dt>
              <dd data-live={isLive}>
                {formatLap(
                  isLive ? telemetry.lap_time : laps[lapNumber - 1].time,
                  isLive ? 1 : 3,
                )}
              </dd>
            </div>
            {isLive ? (
              <div>
                <dt>Last lap</dt>
                <dd>
                  {telemetry.last_lap === null
                    ? "None yet"
                    : formatLap(telemetry.last_lap)}
                </dd>
              </div>
            ) : (
              <div>
                <dt>Best lap</dt>
                <dd>{best}</dd>
              </div>
            )}
          </>
        ) : (
          <>
            <div className="lap-choice">
              <dt>
                <span title="Laps with the last setup you drove">
                  Average of {count}
                </span>
              </dt>
              <dd>
                {times.length
                  ? formatLap(
                      times.reduce((total, time) => total + time, 0) /
                        times.length,
                    )
                  : "None yet"}
              </dd>
            </div>
            <div>
              <dt>Best lap</dt>
              <dd>{best}</dd>
            </div>
          </>
        )}
        <div>
          <dt>Top speed</dt>
          <dd>{summary ? `${summary.top_speed} km/h` : "None yet"}</dd>
        </div>
        <div>
          <dt>Wheel spin</dt>
          <dd>{summary ? `${summary.wheel_spin_percent}%` : "0%"}</dd>
        </div>
        <div>
          <dt>Locking</dt>
          <dd>{summary ? `${summary.front_lock_percent}%` : "0%"}</dd>
        </div>
      </dl>
      <Segmented
        label="Telemetry of"
        value={shown}
        onChange={onShow}
        options={[
          { value: "lap", label: "Lap" },
          { value: "session", label: "Session" },
        ]}
      />
    </div>
  );
}

type DetailsProps = {
  version: Version;
  view: LapView;
  selected: Turn | undefined;
  onSelect: (turn: string) => void;
  onAsk: ((turn: string) => void) | undefined; // without the engineer there is nobody to ask
};

export function LapDetails({
  version,
  view,
  selected,
  onSelect,
  onAsk,
}: DetailsProps) {
  const { summary, turns, worst_turns: worstTurns } = view;
  const [slowNeutral, mediumNeutral, fastNeutral] =
    NEUTRAL_BALANCE_DEGREES[version];
  const position = selected ? turns.indexOf(selected) : 0;
  const neighbour = (step: number) =>
    turns[(position + step + turns.length) % turns.length].turn;

  return (
    <div className="lap-details">
      <section aria-labelledby="balance-title">
        <h3 id="balance-title">Balance by corner speed</h3>
        <BalanceScale />
        <BalanceRow
          label="Slow"
          value={summary?.balance_slow ?? null}
          offset={slowNeutral}
        />
        <BalanceRow
          label="Medium"
          value={summary?.balance_medium ?? null}
          offset={mediumNeutral}
        />
        <BalanceRow
          label="Fast"
          value={summary?.balance_fast ?? null}
          offset={fastNeutral}
        />
      </section>

      {worstTurns.length > 0 && (
        <section className="worst-turns" aria-labelledby="worst-title">
          <h3 id="worst-title">Worst turns</h3>
          {worstTurns.map(({ turn, phase, balance, deviation }) => (
            <button
              key={turn}
              aria-pressed={turn === selected?.turn}
              onClick={() => onSelect(turn)}
            >
              <b>T{turn}</b>
              <span>
                {deviation < 0 ? "Oversteer" : "Understeer"} on {phase}
              </span>
              <strong>{balance.toFixed(1)}°</strong>
            </button>
          ))}
        </section>
      )}

      {selected && (
        <section className="turn-details" aria-labelledby="turn-title">
          <div className="turn-top">
            <h3 id="turn-title" aria-live="polite">
              Turn {selected.turn}
            </h3>
            <button
              aria-label="Previous turn"
              onClick={() => onSelect(neighbour(-1))}
            >
              <Arrow to="left" />
            </button>
            <button
              aria-label="Next turn"
              onClick={() => onSelect(neighbour(1))}
            >
              <Arrow to="right" />
            </button>
            {onAsk && (
              <button className="turn-ask" onClick={() => onAsk(selected.turn)}>
                Ask about it
              </button>
            )}
          </div>
          <PhaseRow
            label="Entry"
            value={selected.balance_entry}
            offset={neutralOffset(selected.apex_speed_kmh, version)}
          />
          <PhaseRow
            label="Exit"
            value={selected.balance_exit}
            offset={neutralOffset(selected.apex_speed_kmh, version)}
          />
          <dl>
            <div>
              <dt>Slowest point</dt>
              <dd>
                {selected.apex_speed_kmh} km/h, gear {selected.apex_gear}
              </dd>
            </div>
            <div>
              <dt>Braking starts</dt>
              <dd>
                {selected.braking_point_m
                  ? `${selected.braking_point_m} m before`
                  : "No braking"}
              </dd>
            </div>
            <div>
              <dt>Front locking</dt>
              <dd>{percent(selected.front_lock_percent)}</dd>
            </div>
            <div>
              <dt>Rear wheel spin</dt>
              <dd>{percent(selected.wheel_spin_percent)}</dd>
            </div>
          </dl>
        </section>
      )}
    </div>
  );
}

/** What to show while there are no laps of this track. */
export function TelemetryHint({
  telemetry,
  sameTrack,
}: {
  telemetry: Telemetry | null;
  sameTrack: boolean;
}) {
  return (
    <p className="telemetry-hint">
      {!telemetry
        ? "Connecting to the app."
        : !telemetry.listening
          ? "Another program is using port 20778. Close it and open the app again."
          : (telemetry.live.summary || telemetry.session_laps > 0) && !sameTrack
            ? "Your last laps are from another track. Choose it above to see them."
            : telemetry.receiving
              ? "Receiving from the game. Start driving to see how the car behaves in every turn."
              : "No data yet. Set UDP port 20778 and format 2025 in the game. If you use F1 Sound Bridge, forward UDP to port 20778 instead."}
    </p>
  );
}
