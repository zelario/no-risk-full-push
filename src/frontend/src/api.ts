import type {
  Conditions,
  SliderName,
  Sliders,
  Version,
  Mode,
  Weather,
} from "./setup";

export type Point = [number, number];
export type Corner = { number: string; outline_index: number };
export type Track = {
  track_id: string;
  name: string;
  country: string;
  is_mod: boolean;
  length_km: number;
  is_custom: boolean;
  description: string;
  outline: Point[];
  corners: Corner[];
};
export type Baseline = {
  sliders: Sliders;
  donor_tracks: { track_id: string; name: string; similarity: number }[];
  notices: ("other_modes" | "reference_tracks")[];
};
export type SourceSetup = Sliders & {
  setup_id: string;
  source_name: string;
  lap_time_display: string;
  source_url: string;
};
export type SavedSetup = {
  setup_id: string;
  name: string;
  version: Version;
  track_id: string;
  sliders: Sliders;
};
export type Change = {
  slider: SliderName;
  value: number;
  size: "small" | "medium" | "large";
  reason: string;
};
export type EngineerDepth = "fast" | "deep";
export type AgentSuggestionItem = {
  slider: SliderName;
  value: number;
  reason: string;
};
export type AgentSuggestions = {
  suggestion_id: number;
  version: Version;
  track_id: string;
  changes: AgentSuggestionItem[];
  note: string;
};
export type EngineerReply = { reply: string; changes: Change[] };
export type TelemetrySummary = {
  lap_times: number[];
  balance_slow: number | null;
  balance_medium: number | null;
  balance_fast: number | null;
  wheel_spin_percent: number;
  front_lock_percent: number;
  rear_lock_percent: number;
  top_speed: number;
};
/** One turn, as the driver took it. Balance: positive is understeer, negative is oversteer. */
export type Turn = {
  turn: string;
  balance_entry: number | null;
  balance_exit: number | null;
  apex_speed_kmh: number;
  apex_gear: number;
  braking_point_m: number | null;
  front_lock_percent: number | null;
  wheel_spin_percent: number | null;
};
export type WorstTurn = {
  turn: string;
  phase: "entry" | "exit";
  balance: number;
  deviation: number;
};
/** The lap being driven, a finished lap or the average of the session. */
export type LapView = {
  summary: TelemetrySummary | null;
  turns: Turn[];
  worst_turns: WorstTurn[];
};
export type Session = {
  laps: (LapView & { time: number })[];
  average: LapView;
}; // the average only has the laps with the last setup
/** A finished lap to play again, with one value every step_m from the finish line. */
export type LapTrace = {
  step_m: number;
  length_m: number;
  time: number[];
  speed: number[];
  gear: number[];
  throttle: number[];
  brake: number[];
};
export type RadioBinding = {
  kind: "keyboard" | "xinput" | "joystick";
  code: number;
  device_index: number;
  label: string;
};
export type RadioSettings = {
  enabled: boolean;
  binding: RadioBinding | null;
  mic_index: number | null;
  voice: string;
};
export type AudioDevice = { index: number; name: string; is_default: boolean };
export type RadioExchange = {
  exchange_id: number;
  transcript: string;
  reply: string;
  changes: Change[];
  setup_before: Sliders;
  version: Version;
  track_id: string;
  mode: Mode;
};
export type RadioState = {
  status: "off" | "idle" | "recording" | "thinking" | "speaking";
  enabled: boolean;
  binding_label: string | null;
  pending_transcript?: string | null;
  error: string | null;
  last_exchange: RadioExchange | null;
};
export type RadioConfig = {
  settings: RadioSettings;
  state: RadioState;
  devices: AudioDevice[];
};
export type WeatherStep = {
  time_offset_min: number;
  weather: string;
  rain_percent: number;
  track_temp_c: number | null;
};
export type TrackEnergyProfile = "energy_rich" | "balanced" | "energy_starved";

export type ErsTracePoint = {
  progress: number;
  store_percent: number;
  clipping: boolean;
};

export type ErsLapPoint = {
  lap_number: number;
  store_percent: number;
  hit_ceiling: boolean;
  neutralized?: boolean;
};

export type ErsAdviceF125 = {
  version: "f1_25";
  track_profile: TrackEnergyProfile;
  store_percent: number;
  deploy_mode: string;
  harvested_mguk_mj: number;
  harvested_mguh_mj: number;
  harvested_mj: number;
  deployed_mj: number;
  net_last_lap_percent: number | null;
  target_reserve_percent: number;
  hit_ceiling_last_lap: boolean;
  deploy_cap_hit_last_lap: boolean;
  delta_to_car_ahead_s: number | null;
  in_attack_window: boolean;
  lap_history: ErsLapPoint[];
  action: "save" | "balanced" | "push";
};

export type ErsAdviceF126 = {
  version: "f1_26";
  track_profile: TrackEnergyProfile;
  store_percent: number;
  deploy_mode: string;
  harvested_mj: number;
  deployed_mj: number;
  harvested_last_lap_mj: number | null;
  deployed_last_lap_mj: number | null;
  harvest_limit_mj: number | null;
  min_store_last_lap_percent: number | null;
  net_last_lap_percent: number | null;
  clipping_distance_last_lap_m: number;
  clipping_now: boolean;
  clipping_risk: boolean;
  hit_ceiling_last_lap: boolean;
  delta_to_car_ahead_s: number | null;
  in_attack_window: boolean;
  last_lap_trace: ErsTracePoint[];
  avg_lap_trace?: ErsTracePoint[];
  live_trace?: ErsTracePoint[];
  action: "save" | "balanced" | "push";
};

export type ErsAdvice = ErsAdviceF125 | ErsAdviceF126;
export type TyreSummary = {
  compound: string;
  age_laps: number;
  max_wear_percent: number;
  wear_per_wheel: number[];
  wear_per_lap_percent: number | null;
};
export type RaceLapPoint = {
  lap_number: number;
  time_s: number;
  max_wear_percent: number | null;
  compound: string | null;
  is_clean: boolean;
  stint: number;
};
export type RaceTurnMetric = {
  turn: string;
  time_loss_s: number | null;
  wear_delta_percent: number | null;
  apex_speed_kmh: number | null;
};
export type RaceState = {
  current_lap: number;
  total_laps: number;
  safety_car: "none" | "sc" | "vsc" | "formation" | "red_flag";
  weather_now: string;
  rain_forecast: WeatherStep[];
  ers: ErsAdvice | null;
  tyres: TyreSummary | null;
  lap_history: RaceLapPoint[];
  turn_metrics: RaceTurnMetric[];
};
export type Telemetry = {
  listening: boolean;
  receiving: boolean;
  version: Version | null;
  track_id: string | null;
  track_length?: number;
  mode: Mode | null;
  weather: Weather | null;
  lap_progress: number | null;
  lap_time: number;
  last_lap: number | null;
  setup: Sliders | null;
  live: LapView;
  latest_turn: string | null;
  session_laps: number;
  team_key?: string | null;
  team_color?: string | null;
  race?: RaceState | null;
  radio?: RadioState;
  agent_suggestions?: AgentSuggestions | null;
};

/** The message is the code sent by the server, such as "rate_limited", or "offline". */
export class ApiError extends Error {}

export const ENGINEER_ERRORS: Record<string, string> = {
  missing_key:
    "The Gemini key is missing. Add GEMINI_API_KEY to the .env file and open the app again.",
  invalid_key:
    "Gemini refused the key. Check GEMINI_API_KEY in the .env file and open the app again.",
  rate_limited:
    "Gemini quota reached. The engineer and voice radio were disabled for this session.",
  quota_exhausted:
    "Gemini quota reached. The engineer and voice radio were disabled for this session. Reopen the app later to check again.",
  offline: "The app is not responding. Reopen the app.",
  failed: "Gemini did not give a usable answer. Send the message again.",
  mic_unavailable:
    "Could not open the selected microphone. Check your audio device in Settings.",
  stt_failed:
    "Could not transcribe the voice message locally. Try speaking again.",
};

async function request<Result>(path: string, body?: unknown): Promise<Result> {
  let response: Response;
  try {
    response = await fetch(
      path,
      body === undefined
        ? undefined
        : {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
          },
    );
  } catch {
    throw new ApiError("offline");
  }
  if (!response.ok) {
    const problem = await response.json().catch(() => null);
    throw new ApiError(
      typeof problem?.detail === "string" ? problem.detail : "failed",
    );
  }
  return response.json();
}

export const getTracks = () => request<Track[]>("/api/tracks");
/** "unverified" means that Gemini did not answer, for example without internet. */
export type EngineerKey =
  "valid" | "missing" | "invalid" | "unverified" | "quota_exhausted";
export const getEngineerKey = () =>
  request<{ key: EngineerKey }>("/api/engineer").then(({ key }) => key);
export const getSession = () => request<Session | null>("/api/session");
export const getLapTrace = (number: number) =>
  request<LapTrace>(`/api/session/laps/${number}/trace`);
export const getSetups = (conditions: Conditions) =>
  request<SourceSetup[]>(`/api/setups?${new URLSearchParams(conditions)}`);
export const getMySetups = (version: Version, track_id: string) =>
  request<SavedSetup[]>(
    `/api/my-setups?${new URLSearchParams({ version, track_id })}`,
  );
export const saveMySetup = (
  name: string,
  version: Version,
  track_id: string,
  sliders: Sliders,
) =>
  request<SavedSetup>("/api/my-setups", { name, version, track_id, sliders });
export async function deleteMySetup(setup_id: string): Promise<void> {
  const response = await fetch(
    `/api/my-setups/${encodeURIComponent(setup_id)}`,
    { method: "DELETE" },
  );
  if (!response.ok) throw new ApiError("failed");
}
export const getBaseline = (conditions: Conditions) =>
  request<Baseline>("/api/interpolate", conditions);
export type ChatMessage = { role: "driver" | "engineer"; text: string };
export const addOtherTrack = (messages: ChatMessage[]) =>
  request<{ reply: string; track_id: string | null }>("/api/tracks/other", {
    messages,
  });
export const matchModTrack = (track_id: string) =>
  request<{ ok: boolean }>("/api/tracks/match", { track_id });
export const askEngineer = (
  conditions: Conditions,
  setup: Sliders,
  messages: ChatMessage[],
  useTelemetry: boolean,
  depth: EngineerDepth = "fast",
) =>
  request<EngineerReply>("/api/engineer", {
    ...conditions,
    setup,
    messages,
    use_telemetry: useTelemetry,
    depth,
  });

export async function clearAgentSuggestions(): Promise<void> {
  const response = await fetch("/api/agent/suggestions", { method: "DELETE" });
  if (!response.ok) throw new ApiError("failed");
}

export const getRadio = () => request<RadioConfig>("/api/radio");
export async function saveRadioSettings(
  settings: RadioSettings,
): Promise<RadioConfig> {
  const response = await fetch("/api/radio/settings", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(settings),
  });
  if (!response.ok) throw new ApiError("failed");
  return response.json();
}
export const bindRadioButton = () =>
  request<{
    binding: RadioBinding | null;
    settings: RadioSettings;
    state: RadioState;
  }>("/api/radio/bind", {});
export const syncRadioContext = (conditions: Conditions, setup: Sliders) =>
  request<{ ok: boolean }>("/api/radio/context", { ...conditions, setup });
export const toggleRadioRecording = () =>
  request<RadioState>("/api/radio/toggle", {});
