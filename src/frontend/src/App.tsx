import { useCallback, useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import {
  clearAgentSuggestions,
  deleteMySetup,
  getBaseline,
  getLapTrace,
  getMySetups,
  getSession,
  getEngineerKey,
  getSetups,
  getTracks,
  matchModTrack,
  saveMySetup,
  syncRadioContext,
  type Baseline,
  type Change,
  type EngineerDepth,
  type EngineerKey,
  type LapView,
  type SavedSetup,
  type Session,
  type SourceSetup,
  type Track,
} from "./api";
import { Engineer, type EngineerHandle } from "./components/Engineer";
import { Flag } from "./components/Flag";
import { RacePanel } from "./components/RacePanel";
import { Replay, type ReplayLap } from "./components/Replay";
import { Settings } from "./components/Settings";
import { SetupSheet } from "./components/SetupSheet";
import {
  LapDetails,
  LapStats,
  TelemetryHint,
  type Shown,
} from "./components/TelemetryPanel";
import { MiniOutline, TrackOutline } from "./components/TrackOutline";
import { TrackPicker } from "./components/TrackPicker";
import { useTelemetry } from "./hooks";
import {
  extractSliders,
  sameSetup,
  type Conditions,
  type SliderName,
  type Sliders,
} from "./setup";
import { downloadSetup, readSetup } from "./setupFile";

const TURN_END_METRES = 50;
const NO_LAP: LapView = { summary: null, turns: [], worst_turns: [] };

type Loaded = {
  conditions: Conditions;
  baseline: Baseline;
  sources: SourceSetup[];
  mySetups: SavedSetup[];
};

export function App() {
  const [conditions, setConditions] = useState<Conditions>(() => ({
    version: "f1_26",
    track_id: localStorage.getItem("track_id") || "spa",
    mode: "tt",
    weather: "dry",
  }));
  const [tracks, setTracks] = useState<Track[]>([]);
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [sliders, setSliders] = useState<Sliders | null>(null);
  const [suggestions, setSuggestions] = useState<Partial<Sliders>>({});
  const [importError, setImportError] = useState<string | null>(null);
  const [engineerKey, setEngineerKey] = useState<EngineerKey | null>(null); // null until the server answers
  const [engineerWanted, setEngineerWanted] = useState(
    localStorage.getItem("engineer") !== "off",
  );
  const [engineerDepth, setEngineerDepth] = useState<EngineerDepth>(() =>
    localStorage.getItem("engineer_depth") === "deep" ? "deep" : "fast",
  );
  const [offline, setOffline] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [adjusting, setAdjusting] = useState(false); // the setup opens with its sliders, and the track makes room
  const [saving, setSaving] = useState(false);
  const [saveName, setSaveName] = useState("");
  const [chosenTurn, setChosenTurn] = useState<string | null>(null);
  const [session, setSession] = useState<Session | null>(null);
  const [shown, setShown] = useState<Shown>("lap");
  const [chosenLap, setChosenLap] = useState<number | null>(null); // null follows the lap being driven
  const [replay, setReplay] = useState<ReplayLap | null>(null);
  const [replayPoint, setReplayPoint] = useState(0);
  const importedSliders = useRef<Sliders | null>(null);
  const gameSession = useRef(""); // the last one seen in the game
  const keepsSetup = useRef(false); // the next base setup does not replace the sliders
  const lastGameSetup = useRef<Sliders | null>(null); // last setup synced from the game via UDP
  const lastAgentSuggestionId = useRef(0);
  const filePicker = useRef<HTMLInputElement>(null);
  const picker = useRef<HTMLDialogElement>(null);
  const engineer = useRef<EngineerHandle>(null);
  const telemetry = useTelemetry();

  function change(part: Partial<Conditions>) {
    keepsSetup.current = false;
    lastGameSetup.current = null;
    setSaving(false);
    if (part.track_id) localStorage.setItem("track_id", part.track_id);
    setConditions((current) => ({ ...current, ...part }));
  }

  useEffect(() => {
    getEngineerKey().then(setEngineerKey, () => setOffline(true));
    getTracks().then(
      (list) => {
        setTracks(list);
        setConditions((current) =>
          list.some((item) => item.track_id === current.track_id)
            ? current
            : { ...current, track_id: "spa" },
        );
      },
      () => setOffline(true),
    );
  }, [attempt]);

  useEffect(() => {
    let outdated = false;
    Promise.all([
      getBaseline(conditions),
      getSetups(conditions),
      getMySetups(conditions.version, conditions.track_id),
    ]).then(
      ([baseline, sources, mySetups]) => {
        if (outdated) return;
        setLoaded({ conditions, baseline, sources, mySetups });
        if (!keepsSetup.current) {
          setSliders(importedSliders.current ?? baseline.sliders);
          setSuggestions({});
        }
        importedSliders.current = null;
        keepsSetup.current = false;
        setImportError(null);
        setOffline(false);
      },
      () => !outdated && setOffline(true),
    );
    return () => {
      outdated = true;
    };
  }, [conditions, attempt]);

  // Follow the game when its track or version changes.
  const { version, track_id } = telemetry ?? {};
  useEffect(() => {
    if (version) {
      const session = [version, track_id].join();
      const isShown =
        session === [conditions.version, conditions.track_id].join();
      const isAdjusted =
        !!loaded && !!sliders && !sameSetup(loaded.baseline.sliders, sliders);
      keepsSetup.current =
        session === gameSession.current && isShown && isAdjusted;
      if (!isShown) lastGameSetup.current = null;
      gameSession.current = session;
      setConditions((current) => ({
        ...current,
        version,
        track_id: track_id ?? current.track_id,
      }));
    }
  }, [version, track_id]);

  // Automatically sync sliders from the car's live UDP setup whenever the game sends a new one.
  const liveGameSetup = telemetry?.receiving ? telemetry.setup : null;
  const liveMatchesShown =
    !!loaded &&
    telemetry?.version === loaded.conditions.version &&
    telemetry?.track_id === loaded.conditions.track_id;
  useEffect(() => {
    if (!liveGameSetup || !liveMatchesShown) return;
    if (
      !lastGameSetup.current ||
      !sameSetup(lastGameSetup.current, liveGameSetup)
    ) {
      lastGameSetup.current = liveGameSetup;
      setSliders(liveGameSetup);
      setSuggestions((current) => {
        const remaining = Object.entries(current).filter(
          ([key, target]) => liveGameSetup[key as SliderName] !== target,
        );
        return remaining.length === Object.keys(current).length
          ? current
          : Object.fromEntries(remaining);
      });
    }
  }, [liveGameSetup, liveMatchesShown]);

  // Apply setup suggestions pushed via /api/agent/suggestions.
  const externalSuggestions = telemetry?.agent_suggestions ?? null;
  useEffect(() => {
    if (!externalSuggestions) {
      lastAgentSuggestionId.current = 0;
      return;
    }
    if (
      !loaded ||
      externalSuggestions.suggestion_id <= lastAgentSuggestionId.current
    ) {
      return;
    }
    if (
      externalSuggestions.version !== loaded.conditions.version ||
      externalSuggestions.track_id !== loaded.conditions.track_id
    ) {
      return;
    }
    lastAgentSuggestionId.current = externalSuggestions.suggestion_id;
    setSuggestions(
      Object.fromEntries(
        externalSuggestions.changes.map(({ slider, value }) => [slider, value]),
      ),
    );
  }, [externalSuggestions, loaded]);

  // Keep the backend radio aligned with the track and setup currently shown on screen.
  useEffect(() => {
    if (!loaded || !sliders) return;
    const timer = window.setTimeout(() => {
      syncRadioContext(loaded.conditions, sliders).catch(() => {});
    }, 250);
    return () => clearTimeout(timer);
  }, [loaded, sliders]);

  // Auto-disable the engineer and voice radio if Gemini hits a quota limit over radio.
  const radioError = telemetry?.radio?.error;
  useEffect(() => {
    if (radioError === "rate_limited" && engineerKey !== "quota_exhausted") {
      changeLayout(() => setEngineerKey("quota_exhausted"));
    }
  }, [radioError, engineerKey]);

  // While driving, the details follow the car. A turn chosen by hand stays until the car passes the next one.
  const latestTurn = telemetry?.latest_turn;
  const followsCar = shown === "lap" && chosenLap === null && !replay;
  useEffect(() => {
    if (latestTurn && followsCar) setChosenTurn(latestTurn);
  }, [latestTurn, followsCar]);

  // The finished laps only change at the line, so they are not part of the live updates.
  const sessionLaps = telemetry?.session_laps ?? 0;
  useEffect(() => {
    let outdated = false;
    if (!sessionLaps) {
      setSession(null);
      setChosenLap(null);
      setReplay(null);
    } else {
      getSession().then(
        (loadedSession) => !outdated && setSession(loadedSession),
        () => {},
      ); // the next lap tries again
    }
    return () => {
      outdated = true;
    };
  }, [sessionLaps, track_id, version]);

  const changeSlider = useCallback(
    (name: SliderName, value: number) =>
      setSliders((current) => current && { ...current, [name]: value }),
    [],
  );
  const suggest = useCallback(
    (changes: Change[]) =>
      setSuggestions(
        Object.fromEntries(changes.map(({ slider, value }) => [slider, value])),
      ),
    [],
  );

  /** Move the columns smoothly to their new places. */
  function changeLayout(apply: () => void) {
    if (document.startViewTransition)
      document.startViewTransition(() => flushSync(apply));
    else apply();
  }

  function switchEngineer(on: boolean) {
    localStorage.setItem("engineer", on ? "on" : "off");
    changeLayout(() => setEngineerWanted(on));
  }

  function switchEngineerDepth(depth: EngineerDepth) {
    localStorage.setItem("engineer_depth", depth);
    setEngineerDepth(depth);
  }

  async function importSetup(file: File) {
    try {
      const setup = await readSetup(
        file,
        tracks.map((candidate) => candidate.track_id),
      );
      keepsSetup.current = false;
      importedSliders.current = setup.sliders; // shown once the base setup of its track arrives
      setConditions(setup.conditions);
    } catch (problem) {
      setImportError((problem as Error).message);
    }
  }

  async function selectAddedTrack(track_id: string) {
    setTracks(await getTracks());
    change({ track_id });
  }

  const track = tracks.find(
    (candidate) => candidate.track_id === conditions.track_id,
  );
  const replayProgress = replay
    ? (replayPoint * replay.trace.step_m) / replay.trace.length_m
    : 0;
  // A turn counts once the car is out of it, the same as live.
  const passedTurns =
    replay &&
    track?.corners
      .filter(
        ({ outline_index }) =>
          outline_index / track.outline.length +
            TURN_END_METRES / replay.trace.length_m <=
          replayProgress,
      )
      .map(({ number }) => number);
  const lastPassedTurn = passedTurns?.at(-1);
  useEffect(() => {
    if (lastPassedTurn) setChosenTurn(lastPassedTurn);
  }, [lastPassedTurn]);

  if (!track || !loaded || !sliders || !engineerKey) {
    return (
      <main className="start">
        {offline ? (
          <>
            <p>The app is not responding. Reopen the app and try again.</p>
            <button className="main" onClick={() => setAttempt(attempt + 1)}>
              Try again
            </button>
          </>
        ) : (
          <p>Preparing the setups</p>
        )}
      </main>
    );
  }

  const { baseline, sources, mySetups } = loaded;

  async function handleSaveSetup() {
    const name = saveName.trim();
    if (!name || !sliders || !loaded) return;
    try {
      const saved = await saveMySetup(
        name,
        loaded.conditions.version,
        loaded.conditions.track_id,
        sliders,
      );
      setLoaded(
        (current) =>
          current && { ...current, mySetups: [...current.mySetups, saved] },
      );
      setSaveName("");
      setSaving(false);
    } catch {
      setOffline(true);
    }
  }

  async function handleDeleteSetup(setupId: string) {
    try {
      await deleteMySetup(setupId);
      setLoaded(
        (current) =>
          current && {
            ...current,
            mySetups: current.mySetups.filter(
              (item) => item.setup_id !== setupId,
            ),
          },
      );
    } catch {
      setOffline(true);
    }
  }
  const hasEngineer = engineerKey === "valid" || engineerKey === "unverified";
  const engineerOn = hasEngineer && engineerWanted;
  const totalSimilarity = baseline.donor_tracks.reduce(
    (total, donor) => total + donor.similarity,
    0,
  );
  const usesReferences = baseline.notices.includes("reference_tracks");
  // Custom "Other" tracks have no map or turn data, so they are setup-only.
  const isCustom = track.is_custom;
  const setupOpen = adjusting || isCustom;
  const gameTrack = isCustom ? null : (telemetry?.track_id ?? null);
  const unrecognisedMod = Boolean(
    telemetry?.receiving &&
    telemetry.track_id === null &&
    (telemetry.track_length ?? 0) > 0,
  );
  const sameTrackAsGame =
    !isCustom &&
    telemetry?.version === conditions.version &&
    gameTrack === conditions.track_id;
  const gameSetup = telemetry?.receiving ? telemetry.setup : null;
  const canUseGameSetup = !!gameSetup && !sameSetup(gameSetup, sliders);
  const hasTelemetry =
    sameTrackAsGame &&
    !!telemetry &&
    (telemetry.live.summary !== null || sessionLaps > 0);
  const laps = session?.laps ?? [];
  const lapNumber = Math.min(chosenLap ?? Infinity, laps.length + 1);
  const replayedLap = replay && laps[replay.number - 1];
  const view: LapView = !hasTelemetry
    ? NO_LAP
    : replayedLap
      ? {
          ...replayedLap,
          turns: replayedLap.turns.filter(({ turn }) =>
            passedTurns!.includes(turn),
          ),
        }
      : shown === "session"
        ? (session?.average ?? NO_LAP)
        : (laps[lapNumber - 1] ?? telemetry.live);
  const { turns } = view;
  const selectedTurn =
    turns.find(({ turn }) => turn === chosenTurn) ??
    turns.find(({ turn }) => turn === view.worst_turns[0]?.turn);
  async function openReplay() {
    const number =
      shown === "lap" ? Math.min(lapNumber, laps.length) : laps.length;
    try {
      const trace = await getLapTrace(number);
      setReplayPoint(0);
      setReplay({ number, trace });
    } catch {
      setOffline(true);
    }
  }

  const askAboutTurn = engineerOn
    ? (number: string) => engineer.current?.mentionCorner(number)
    : undefined;

  const isRaceView = Boolean(telemetry?.race) && sameTrackAsGame && !isCustom;

  return (
    <main className="page">
      <header>
        <button
          className="track-button"
          onClick={() => picker.current?.showModal()}
          aria-haspopup="dialog"
        >
          <Flag country={track.country} />
          <h1>{track.name}</h1>
          <svg viewBox="0 0 24 24" aria-hidden>
            <path d="m6 9 6 6 6-6" />
          </svg>
        </button>
        <Settings
          engineerKey={engineerKey}
          engineerOn={engineerOn}
          onEngineer={switchEngineer}
          engineerDepth={engineerDepth}
          onEngineerDepth={switchEngineerDepth}
          teamKey={telemetry?.team_key ?? null}
          teamColor={telemetry?.team_color ?? null}
        />
      </header>

      {offline && (
        <p className="error" role="alert">
          The app stopped responding. Reopen the app.
        </p>
      )}
      {unrecognisedMod && (
        <p className="error" role="status">
          Unrecognised mod track ({telemetry?.track_length?.toLocaleString()}{" "}
          m). Pick the track you are driving so the app remembers it.{" "}
          <button
            type="button"
            className="text-button"
            onClick={() => picker.current?.showModal()}
          >
            Choose track
          </button>
        </p>
      )}
      {engineerKey === "quota_exhausted" && (
        <p className="error" role="alert">
          Gemini quota reached. Engineer and voice radio were disabled for this
          session.{" "}
          <button
            type="button"
            className="text-button"
            onClick={() =>
              getEngineerKey().then(setEngineerKey, () => setOffline(true))
            }
          >
            Check again
          </button>
        </p>
      )}

      <div
        className="columns"
        data-adjusting={setupOpen}
        data-engineer={engineerOn}
        data-custom={isCustom}
        data-view={isRaceView ? "race" : "tt"}
      >
        {isRaceView ? (
          <RacePanel
            version={loaded.conditions.version}
            track={track}
            telemetry={telemetry}
            sameTrack={sameTrackAsGame}
            onAskTurn={askAboutTurn}
          />
        ) : (
          <>
            {!isCustom && (
              <div className="lap">
                {hasTelemetry && replay && (
                  <Replay
                    key={replay.number}
                    lap={replay}
                    point={replayPoint}
                    onPoint={setReplayPoint}
                    onClose={() => setReplay(null)}
                  />
                )}
                {hasTelemetry && !replay && (
                  <LapStats
                    shown={shown}
                    onShow={setShown}
                    telemetry={telemetry}
                    laps={laps}
                    lapNumber={lapNumber}
                    onLap={(number) =>
                      setChosenLap(number > laps.length ? null : number)
                    }
                    summary={view.summary}
                  />
                )}
                <div className="track-area">
                  <TrackOutline
                    version={loaded.conditions.version}
                    outline={track.outline}
                    corners={track.corners}
                    name={track.name}
                    lengthKm={track.length_km}
                    turns={turns}
                    selected={selectedTurn?.turn}
                    onCornerClick={hasTelemetry ? setChosenTurn : askAboutTurn}
                    carProgress={
                      replay
                        ? replayProgress
                        : telemetry?.receiving && sameTrackAsGame
                          ? telemetry.lap_progress
                          : null
                    }
                  />
                  {hasTelemetry && !replay && laps.length > 0 && (
                    <button className="replay-open" onClick={openReplay}>
                      <svg viewBox="0 0 24 24" aria-hidden>
                        <path d="M8 5.5v13l10.5-6.5z" />
                      </svg>
                      <span>
                        Replay{" "}
                        {shown === "lap" && lapNumber < laps.length
                          ? `lap ${lapNumber}`
                          : "last lap"}
                      </span>
                    </button>
                  )}
                </div>
                {hasTelemetry ? (
                  <LapDetails
                    version={loaded.conditions.version}
                    view={view}
                    selected={selectedTurn}
                    onSelect={setChosenTurn}
                    onAsk={askAboutTurn}
                  />
                ) : (
                  <TelemetryHint
                    telemetry={telemetry}
                    sameTrack={sameTrackAsGame}
                  />
                )}
              </div>
            )}

            <section className="panel setup" aria-labelledby="setup-title">
              <div className="panel-top">
                <h2 id="setup-title">Setup</h2>
                <div className="panel-actions">
                  <button
                    data-visible={Object.keys(suggestions).length > 0}
                    title="Clear highlighted setup suggestions"
                    onClick={() => {
                      setSuggestions({});
                      clearAgentSuggestions().catch(() => {});
                    }}
                  >
                    Clear suggestions
                  </button>
                  <button
                    data-visible={canUseGameSetup}
                    title="Copy the setup of the car in the game"
                    onClick={() => gameSetup && setSliders(gameSetup)}
                  >
                    Use in-game
                  </button>
                  {setupOpen && (
                    <>
                      <button
                        data-visible={!sameSetup(baseline.sliders, sliders)}
                        onClick={() => setSliders(baseline.sliders)}
                      >
                        Reset to base
                      </button>
                      <button
                        aria-expanded={saving}
                        onClick={() => setSaving((open) => !open)}
                      >
                        Save
                      </button>
                      <button onClick={() => filePicker.current?.click()}>
                        Import
                      </button>
                      <button
                        onClick={() =>
                          downloadSetup(loaded.conditions, sliders)
                        }
                      >
                        Export
                      </button>
                    </>
                  )}
                  {!isCustom && (
                    <button
                      aria-expanded={adjusting}
                      onClick={() =>
                        changeLayout(() => setAdjusting(!adjusting))
                      }
                    >
                      {adjusting ? "Done" : "Adjust"}
                    </button>
                  )}
                  <input
                    ref={filePicker}
                    type="file"
                    accept=".json"
                    hidden
                    onChange={(event) => {
                      const file = event.target.files?.[0];
                      if (file) importSetup(file);
                      event.target.value = ""; // lets the same file be chosen again
                    }}
                  />
                </div>
              </div>
              {importError && (
                <p className="error" role="alert">
                  {importError}
                </p>
              )}
              {saving && (
                <form
                  className="save-form"
                  onSubmit={(event) => {
                    event.preventDefault();
                    handleSaveSetup();
                  }}
                >
                  <input
                    type="text"
                    value={saveName}
                    maxLength={80}
                    autoFocus
                    placeholder="Name this setup (e.g. Race high downforce)"
                    onChange={(event) => setSaveName(event.target.value)}
                  />
                  <button
                    className="main"
                    type="submit"
                    disabled={!saveName.trim()}
                  >
                    Save
                  </button>
                  <button
                    className="text-button"
                    type="button"
                    onClick={() => setSaving(false)}
                  >
                    Cancel
                  </button>
                </form>
              )}
              <SetupSheet
                sliders={sliders}
                suggestions={suggestions}
                onChange={changeSlider}
                onAdapt={
                  setupOpen && engineerOn
                    ? (target) =>
                        engineer.current?.ask(`Adapt this setup for ${target}`)
                    : undefined
                }
              />
              {setupOpen && mySetups.length > 0 && (
                <div className="origin">
                  <h3>My setups</h3>
                  {mySetups.map((saved) => {
                    const active = sameSetup(saved.sliders, sliders);
                    return (
                      <div key={saved.setup_id} className="origin-setup">
                        <button
                          aria-pressed={active}
                          title="Load this saved setup"
                          onClick={() => {
                            setSliders(saved.sliders);
                            setSuggestions({});
                          }}
                        >
                          <span>{saved.name}</span>
                        </button>
                        <button
                          className="delete-saved"
                          title="Delete saved setup"
                          aria-label={`Delete ${saved.name}`}
                          onClick={() => handleDeleteSetup(saved.setup_id)}
                        >
                          ×
                        </button>
                      </div>
                    );
                  })}
                </div>
              )}
              {setupOpen && (
                <div className="origin" data-references={usesReferences}>
                  <h3>{usesReferences ? "Reference tracks" : "Setups used"}</h3>
                  {usesReferences
                    ? baseline.donor_tracks.map((donor) => (
                        <button
                          key={donor.track_id}
                          onClick={() => change({ track_id: donor.track_id })}
                        >
                          <MiniOutline
                            outline={
                              tracks.find(
                                (candidate) =>
                                  candidate.track_id === donor.track_id,
                              )?.outline ?? []
                            }
                          />
                          <span>{donor.name}</span>
                          <b title="Weight in the setup">
                            {Math.round(
                              (100 * donor.similarity) / totalSimilarity,
                            )}
                            %
                          </b>
                        </button>
                      ))
                    : sources.map((source, index) => {
                        const sourceSliders = extractSliders(source);
                        const active = sameSetup(sourceSliders, sliders);
                        return (
                          <div key={source.setup_id} className="origin-setup">
                            <button
                              aria-pressed={active}
                              title="Start from this real setup"
                              onClick={() => {
                                setSliders(sourceSliders);
                                setSuggestions({});
                              }}
                            >
                              <span>
                                {source.source_name === "F1Laps"
                                  ? `${source.source_name} #${index + 1}`
                                  : source.source_name}
                              </span>
                              <b>{source.lap_time_display}</b>
                            </button>
                            <a
                              href={source.source_url}
                              target="_blank"
                              rel="noreferrer"
                              title="Open on F1Laps"
                              aria-label={`Open ${source.source_name} on F1Laps`}
                            >
                              ↗
                            </a>
                          </div>
                        );
                      })}
                </div>
              )}
            </section>
          </>
        )}

        {/* Another track, game or session starts a new conversation. The weather does not. */}
        {/* Turned off, it is only hidden, so the conversation is still there later. */}
        {hasEngineer && (
          <Engineer
            key={[
              loaded.conditions.version,
              loaded.conditions.track_id,
              loaded.conditions.mode,
              isRaceView ? "race-live" : "setup",
            ].join()}
            ref={engineer}
            isRace={isRaceView}
            depth={engineerDepth}
            trackNotes={track.description}
            conditions={loaded.conditions}
            sliders={sliders}
            useTelemetry={sameTrackAsGame}
            suggestions={suggestions}
            radio={telemetry?.radio}
            onSuggest={suggest}
            onQuotaExhausted={() =>
              changeLayout(() => setEngineerKey("quota_exhausted"))
            }
          />
        )}
      </div>

      <TrackPicker
        dialog={picker}
        tracks={tracks}
        selected={conditions.track_id}
        canAddTracks={engineerOn}
        onAdded={selectAddedTrack}
        onSelect={(track_id) => {
          if (unrecognisedMod) {
            void matchModTrack(track_id).catch(() => {});
          }
          change({ track_id });
        }}
        onQuotaExhausted={() =>
          changeLayout(() => setEngineerKey("quota_exhausted"))
        }
      />
    </main>
  );
}
