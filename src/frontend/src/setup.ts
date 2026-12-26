export type Version = "f1_25" | "f1_26";
export type Mode = "race" | "tt";
export type Weather = "dry" | "wet";
export type Conditions = { version: Version; track_id: string; mode: Mode; weather: Weather };

type SliderInfo = { label: string; min: number; max: number; step: number; unit: string };

/** Same limits as SLIDERS in src/models.py, in the order the game shows them. */
export const SLIDERS = {
  front_wing: { label: "Front wing", min: 0, max: 50, step: 1, unit: "" },
  rear_wing: { label: "Rear wing", min: 0, max: 50, step: 1, unit: "" },
  diff_on_throttle: { label: "On throttle", min: 10, max: 100, step: 5, unit: "%" },
  diff_off_throttle: { label: "Off throttle", min: 10, max: 100, step: 5, unit: "%" },
  front_camber: { label: "Front camber", min: -3.5, max: -2.5, step: 0.1, unit: "°" },
  rear_camber: { label: "Rear camber", min: -2.2, max: -0.7, step: 0.1, unit: "°" },
  front_toe: { label: "Front toe", min: 0, max: 0.5, step: 0.01, unit: "°" },
  rear_toe: { label: "Rear toe", min: 0, max: 0.5, step: 0.01, unit: "°" },
  front_suspension: { label: "Front", min: 1, max: 41, step: 1, unit: "" },
  rear_suspension: { label: "Rear", min: 1, max: 41, step: 1, unit: "" },
  front_arb: { label: "Front anti-roll bar", min: 1, max: 21, step: 1, unit: "" },
  rear_arb: { label: "Rear anti-roll bar", min: 1, max: 21, step: 1, unit: "" },
  front_ride_height: { label: "Front ride height", min: 10, max: 40, step: 1, unit: "" },
  rear_ride_height: { label: "Rear ride height", min: 40, max: 100, step: 1, unit: "" },
  brake_pressure: { label: "Pressure", min: 80, max: 100, step: 1, unit: "%" },
  brake_bias: { label: "Front bias", min: 50, max: 70, step: 1, unit: "%" },
  fr_pressure: { label: "Front right", min: 22.5, max: 29.5, step: 0.1, unit: "psi" },
  fl_pressure: { label: "Front left", min: 22.5, max: 29.5, step: 0.1, unit: "psi" },
  rr_pressure: { label: "Rear right", min: 20.5, max: 26.5, step: 0.1, unit: "psi" },
  rl_pressure: { label: "Rear left", min: 20.5, max: 26.5, step: 0.1, unit: "psi" },
} satisfies Record<string, SliderInfo>;

export type SliderName = keyof typeof SLIDERS;
export type Sliders = Record<SliderName, number>;
export const SLIDER_NAMES = Object.keys(SLIDERS) as SliderName[];

export const SECTIONS: { title: string; sliders: SliderName[] }[] = [
  { title: "Aerodynamics", sliders: ["front_wing", "rear_wing"] },
  { title: "Differential", sliders: ["diff_on_throttle", "diff_off_throttle"] },
  { title: "Suspension geometry", sliders: ["front_camber", "rear_camber", "front_toe", "rear_toe"] },
  {
    title: "Suspension",
    sliders: ["front_suspension", "rear_suspension", "front_arb", "rear_arb", "front_ride_height", "rear_ride_height"],
  },
  { title: "Brakes", sliders: ["brake_pressure", "brake_bias"] },
  { title: "Tyres", sliders: ["fr_pressure", "fl_pressure", "rr_pressure", "rl_pressure"] },
];

const digitsOf = (name: SliderName) => (SLIDERS[name].step >= 1 ? 0 : SLIDERS[name].step === 0.1 ? 1 : 2);

export function formatSlider(name: SliderName, value: number): string {
  const { unit } = SLIDERS[name];
  return value.toFixed(digitsOf(name)) + (unit === "psi" ? "" : unit);
}

/** How far a slider still has to move, such as "+3" or "-0.1". */
export function formatDifference(name: SliderName, from: number, to: number): string {
  return (to > from ? "+" : "") + (to - from).toFixed(digitsOf(name));
}

export function sameSlider(first: Sliders, second: Sliders, name: SliderName): boolean {
  return first[name] === second[name];
}

export function sameSetup(first: Sliders, second: Sliders): boolean {
  return SLIDER_NAMES.every((name) => sameSlider(first, second, name));
}

/** Matches NEUTRAL_BALANCE_DEGREES in src/lap_analysis.py (slow, medium, fast). */
export const NEUTRAL_BALANCE_DEGREES: Record<Version, [number, number, number]> = {
  f1_25: [1.5, 1.7, 0.6],
  f1_26: [1.8, 2.0, 0.8],
};

export function neutralOffset(speedKmh: number, version: Version): number {
  const [slow, medium, fast] = NEUTRAL_BALANCE_DEGREES[version];
  if (speedKmh < 130) return slow;
  if (speedKmh < 210) return medium;
  return fast;
}

export function extractSliders(source: Sliders): Sliders {
  return Object.fromEntries(SLIDER_NAMES.map((name) => [name, source[name]])) as Sliders;
}
