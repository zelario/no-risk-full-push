type AccentPresetKey =
  | "ferrari"
  | "mclaren"
  | "mercedes"
  | "redbull"
  | "aston"
  | "alpine"
  | "sauber"
  | "mono";

export type AccentChoice = "auto" | AccentPresetKey;

type AccentTokens = {
  accent: string;
  press: string;
  tint: string;
  onAccent: string;
};

type AccentPreset = {
  key: AccentPresetKey;
  label: string;
  swatch: string;
  light: AccentTokens;
  dark: AccentTokens;
};

export const ACCENT_PRESETS: AccentPreset[] = [
  {
    key: "ferrari",
    label: "F1 Red",
    swatch: "#dc2626",
    light: {
      accent: "#c81e1e",
      press: "#9f1616",
      tint: "#fde8e8",
      onAccent: "#ffffff",
    },
    dark: {
      accent: "#e53935",
      press: "#ef5350",
      tint: "#362121",
      onAccent: "#ffffff",
    },
  },
  {
    key: "mclaren",
    label: "Papaya",
    swatch: "#ff8000",
    light: {
      accent: "#c85600",
      press: "#a24400",
      tint: "#fff0e2",
      onAccent: "#ffffff",
    },
    dark: {
      accent: "#ff851b",
      press: "#ffa047",
      tint: "#382719",
      onAccent: "#181818",
    },
  },
  {
    key: "mercedes",
    label: "Petronas",
    swatch: "#00a89c",
    light: {
      accent: "#007d73",
      press: "#006159",
      tint: "#e0f5f3",
      onAccent: "#ffffff",
    },
    dark: {
      accent: "#27d8bd",
      press: "#52e4ce",
      tint: "#1a3330",
      onAccent: "#111b19",
    },
  },
  {
    key: "redbull",
    label: "Red Bull",
    swatch: "#2563eb",
    light: {
      accent: "#1e40af",
      press: "#1e3a8a",
      tint: "#e6edff",
      onAccent: "#ffffff",
    },
    dark: {
      accent: "#4f86f7",
      press: "#74a1ff",
      tint: "#1e2a40",
      onAccent: "#ffffff",
    },
  },
  {
    key: "aston",
    label: "Aston Green",
    swatch: "#158f6e",
    light: {
      accent: "#0c6b58",
      press: "#085243",
      tint: "#e2f3ef",
      onAccent: "#ffffff",
    },
    dark: {
      accent: "#22a57a",
      press: "#3dbd92",
      tint: "#1a3129",
      onAccent: "#ffffff",
    },
  },
  {
    key: "alpine",
    label: "Alpine",
    swatch: "#0ea5e9",
    light: {
      accent: "#0275c2",
      press: "#035d9b",
      tint: "#e3f3fe",
      onAccent: "#ffffff",
    },
    dark: {
      accent: "#38bdf8",
      press: "#67cefb",
      tint: "#1a2f3a",
      onAccent: "#101a20",
    },
  },
  {
    key: "sauber",
    label: "Kick Green",
    swatch: "#22c55e",
    light: {
      accent: "#15803d",
      press: "#116630",
      tint: "#e3f7ea",
      onAccent: "#ffffff",
    },
    dark: {
      accent: "#39d353",
      press: "#5de073",
      tint: "#1b3320",
      onAccent: "#101c12",
    },
  },
  {
    key: "mono",
    label: "Graphite",
    swatch: "#52605d",
    light: {
      accent: "#263230",
      press: "#15201e",
      tint: "#e7eceb",
      onAccent: "#ffffff",
    },
    dark: {
      accent: "#d4d4d4",
      press: "#ececec",
      tint: "#2f2f2f",
      onAccent: "#181818",
    },
  },
];

const TEAM_TO_PRESET: Record<string, AccentPresetKey> = {
  ferrari: "ferrari",
  haas: "ferrari",
  mclaren: "mclaren",
  mercedes: "mercedes",
  redbull: "redbull",
  rb: "redbull",
  aston: "aston",
  alpine: "alpine",
  williams: "redbull",
  sauber: "sauber",
  mono: "mono",
};

const TEAM_DISPLAY_NAMES: Record<string, string> = {
  ferrari: "Ferrari",
  haas: "Haas",
  mclaren: "McLaren",
  mercedes: "Mercedes",
  redbull: "Red Bull",
  rb: "Racing Bulls",
  aston: "Aston Martin",
  alpine: "Alpine",
  williams: "Williams",
  sauber: "Sauber",
  mono: "Graphite",
};

export function loadSavedAccent(): AccentChoice {
  const raw = localStorage.getItem("accent");
  if (raw === "auto") return "auto";
  if (raw && ACCENT_PRESETS.some((item) => item.key === raw)) {
    return raw as AccentPresetKey;
  }
  return "auto";
}

function parseHexRgb(hex: string): [number, number, number] | null {
  const match = /^#([0-9a-f]{6})$/i.exec(hex);
  if (!match) return null;
  const num = parseInt(match[1], 16);
  return [(num >> 16) & 255, (num >> 8) & 255, num & 255];
}

function relativeLuminance([r, g, b]: [number, number, number]): number {
  const linear = [r, g, b].map((channel) => {
    const norm = channel / 255;
    return norm <= 0.03928 ? norm / 12.92 : ((norm + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2];
}

export function describeActiveAccent(
  choice: AccentChoice,
  teamKey: string | null,
  teamColor: string | null,
): string {
  if (choice !== "auto") {
    return (
      ACCENT_PRESETS.find((item) => item.key === choice)?.label ?? "F1 Red"
    );
  }
  if (teamKey && TEAM_DISPLAY_NAMES[teamKey]) {
    return `Auto · ${TEAM_DISPLAY_NAMES[teamKey]}`;
  }
  if (teamColor) {
    return "Auto · Custom livery";
  }
  return "Auto · F1 Red";
}

export function applyAccent(
  choice: AccentChoice,
  theme: string | undefined,
  teamKey: string | null,
  teamColor: string | null,
): void {
  const root = document.documentElement;
  const isDark = theme === "dark";

  if (choice === "auto" && !teamKey && teamColor) {
    const rgb = parseHexRgb(teamColor);
    if (rgb) {
      const lum = relativeLuminance(rgb);
      const onAccent = lum > 0.42 ? "#181818" : "#ffffff";
      root.style.setProperty("--accent", teamColor);
      root.style.setProperty(
        "--accent-press",
        `color-mix(in oklab, ${teamColor} 82%, ${isDark ? "#ffffff" : "#000000"})`,
      );
      root.style.setProperty(
        "--accent-tint",
        `color-mix(in oklab, ${teamColor} ${isDark ? "22%" : "14%"}, var(--surface))`,
      );
      root.style.setProperty("--on-accent", onAccent);
      return;
    }
  }

  const presetKey: AccentPresetKey =
    choice === "auto"
      ? (teamKey && TEAM_TO_PRESET[teamKey]) || "ferrari"
      : choice;
  const preset =
    ACCENT_PRESETS.find((item) => item.key === presetKey) ?? ACCENT_PRESETS[0];
  const tokens = isDark ? preset.dark : preset.light;
  root.style.setProperty("--accent", tokens.accent);
  root.style.setProperty("--accent-press", tokens.press);
  root.style.setProperty("--accent-tint", tokens.tint);
  root.style.setProperty("--on-accent", tokens.onAccent);
}
