import { SLIDERS, SLIDER_NAMES, type Conditions, type Sliders } from "./setup";

const FILE_TYPE = "no-risk-full-push";
const ACCEPTED_FILE_TYPES = new Set([FILE_TYPE, "f1-setup-helper"]);

export function downloadSetup(conditions: Conditions, sliders: Sliders): void {
  const content = JSON.stringify(
    { type: FILE_TYPE, format: 1, ...conditions, sliders },
    null,
    2,
  );
  const link = document.createElement("a");
  link.href = URL.createObjectURL(
    new Blob([content], { type: "application/json" }),
  );
  link.download = `${[conditions.track_id, conditions.version, conditions.mode, conditions.weather].join("-")}.json`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

/** Read an exported file. Throws an error with a message for the driver when it cannot be used. */
export async function readSetup(
  file: File,
  trackIds: string[],
): Promise<{ conditions: Conditions; sliders: Sliders }> {
  const data = await file
    .text()
    .then(JSON.parse)
    .catch(() => null);
  if (
    !ACCEPTED_FILE_TYPES.has(data?.type) ||
    typeof data.sliders !== "object" ||
    data.sliders === null
  ) {
    throw new Error("This file is not a setup exported from this app.");
  }
  const { version, track_id, mode, weather } = data;
  const knownConditions =
    ["f1_25", "f1_26"].includes(version) &&
    trackIds.includes(track_id) &&
    ["race", "tt"].includes(mode) &&
    ["dry", "wet"].includes(weather);
  if (!knownConditions)
    throw new Error(
      "This setup is for a game, track or session the app does not know.",
    );

  for (const name of SLIDER_NAMES) {
    const { label, min, max } = SLIDERS[name];
    const value = data.sliders[name];
    if (typeof value !== "number" || !(value >= min && value <= max)) {
      throw new Error(
        `The value of "${label}" is missing or outside ${min} to ${max}.`,
      );
    }
  }
  const sliders = Object.fromEntries(
    SLIDER_NAMES.map((name) => [name, data.sliders[name]]),
  ) as Sliders;
  return {
    conditions: { version, track_id, mode: "tt", weather: "dry" },
    sliders,
  };
}
