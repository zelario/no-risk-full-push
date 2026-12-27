import { useEffect, useState } from "react";
import {
  ACCENT_PRESETS,
  applyAccent,
  describeActiveAccent,
  loadSavedAccent,
  type AccentChoice,
} from "../accent";
import {
  ENGINEER_ERRORS,
  bindRadioButton,
  getRadio,
  saveRadioSettings,
  type AudioDevice,
  type EngineerDepth,
  type EngineerKey,
  type RadioSettings,
} from "../api";

type SwitchProps = {
  label: string;
  note?: string;
  checked: boolean;
  disabled?: boolean;
  onChange: () => void;
};

function Switch({ label, note, checked, disabled, onChange }: SwitchProps) {
  return (
    <button
      className="switch"
      role="switch"
      aria-checked={checked}
      disabled={disabled}
      onClick={onChange}
    >
      <span>{label}</span>
      <i aria-hidden />
      {note && <small>{note}</small>}
    </button>
  );
}

type Props = {
  engineerKey: EngineerKey;
  engineerOn: boolean;
  onEngineer: (on: boolean) => void;
  engineerDepth: EngineerDepth;
  onEngineerDepth: (depth: EngineerDepth) => void;
  teamKey: string | null;
  teamColor: string | null;
};

/** The button in the corner, with the choices this PC remembers. index.html picks the first theme from the system. */
export function Settings({
  engineerKey,
  engineerOn,
  onEngineer,
  engineerDepth,
  onEngineerDepth,
  teamKey,
  teamColor,
}: Props) {
  const [theme, setTheme] = useState(document.documentElement.dataset.theme);
  const [accent, setAccent] = useState<AccentChoice>(loadSavedAccent);
  const [radio, setRadio] = useState<RadioSettings | null>(null);
  const [devices, setDevices] = useState<AudioDevice[]>([]);
  const [binding, setBinding] = useState(false);

  const keyProblem =
    engineerKey === "missing"
      ? ENGINEER_ERRORS.missing_key
      : engineerKey === "invalid"
        ? ENGINEER_ERRORS.invalid_key
        : engineerKey === "quota_exhausted"
          ? ENGINEER_ERRORS.quota_exhausted
          : undefined;
  const radioBlocked = engineerKey !== "valid" && engineerKey !== "unverified";

  function loadRadio() {
    getRadio().then(
      (config) => {
        setRadio(config.settings);
        setDevices(config.devices);
      },
      () => {},
    );
  }

  useEffect(() => {
    loadRadio();
  }, []);

  useEffect(() => {
    applyAccent(accent, theme, teamKey, teamColor);
  }, [accent, theme, teamKey, teamColor]);

  function switchTheme() {
    const next = theme === "dark" ? "light" : "dark";
    const apply = () => {
      document.documentElement.dataset.theme = next;
      applyAccent(accent, next, teamKey, teamColor);
    };
    localStorage.setItem("theme", next);
    setTheme(next);
    if (document.startViewTransition) document.startViewTransition(apply);
    else apply();
  }

  function chooseAccent(next: AccentChoice) {
    localStorage.setItem("accent", next);
    setAccent(next);
  }

  async function updateRadio(patch: Partial<RadioSettings>) {
    if (!radio) return;
    const next = { ...radio, ...patch };
    setRadio(next);
    try {
      const saved = await saveRadioSettings(next);
      setRadio(saved.settings);
      setDevices(saved.devices);
    } catch {
      loadRadio();
    }
  }

  async function captureBind() {
    if (binding) return;
    setBinding(true);
    try {
      const result = await bindRadioButton();
      setRadio(result.settings);
    } catch {
      loadRadio();
    } finally {
      setBinding(false);
    }
  }

  const activeAccentLabel = describeActiveAccent(accent, teamKey, teamColor);

  return (
    <>
      <button
        className="settings-button"
        popoverTarget="settings"
        aria-label="Settings"
        onClick={loadRadio}
      >
        <svg viewBox="0 0 24 24" aria-hidden>
          <path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z" />
          <circle cx="12" cy="12" r="3" />
        </svg>
      </button>
      <div
        id="settings"
        className="settings"
        popover="auto"
        role="group"
        aria-label="Settings"
      >
        <Switch
          label="Dark mode"
          checked={theme === "dark"}
          onChange={switchTheme}
        />
        <div className="accent-settings">
          <div className="accent-head">
            <span>Accent colour</span>
            <small>{activeAccentLabel}</small>
          </div>
          <div
            className="accent-swatches"
            role="radiogroup"
            aria-label="Accent colour"
          >
            <button
              type="button"
              role="radio"
              aria-checked={accent === "auto"}
              className="accent-auto"
              onClick={() => chooseAccent("auto")}
              title="Match the F1 team you are driving"
            >
              Auto
            </button>
            {ACCENT_PRESETS.map((preset) => (
              <button
                key={preset.key}
                type="button"
                role="radio"
                aria-checked={accent === preset.key}
                aria-label={preset.label}
                title={preset.label}
                className="accent-swatch"
                style={{ "--swatch": preset.swatch }}
                onClick={() => chooseAccent(preset.key)}
              />
            ))}
          </div>
        </div>
        <Switch
          label="Engineer"
          note={keyProblem}
          checked={engineerOn}
          disabled={!!keyProblem}
          onChange={() => onEngineer(!engineerOn)}
        />
        {!keyProblem && engineerOn && (
          <Switch
            label="Deep setup thinking"
            note="Uses Gemini Pro for setup chat (slower, deeper)"
            checked={engineerDepth === "deep"}
            onChange={() =>
              onEngineerDepth(engineerDepth === "deep" ? "fast" : "deep")
            }
          />
        )}
        {radio && (
          <div className="radio-settings">
            <Switch
              label="Voice radio"
              note={radioBlocked ? keyProblem : undefined}
              checked={radio.enabled && !radioBlocked}
              disabled={radioBlocked}
              onChange={() => updateRadio({ enabled: !radio.enabled })}
            />
            {!radioBlocked && (
              <>
                <div className="setting-row">
                  <span>Radio button (tap to toggle)</span>
                  <div className="setting-actions">
                    <button
                      type="button"
                      className="bind-button"
                      disabled={binding}
                      onClick={captureBind}
                    >
                      {binding
                        ? "Press key or button..."
                        : (radio.binding?.label ?? "Not set")}
                    </button>
                    {radio.binding && !binding && (
                      <button
                        type="button"
                        className="text-button"
                        onClick={() => updateRadio({ binding: null })}
                      >
                        Clear
                      </button>
                    )}
                  </div>
                </div>
                <label className="setting-row">
                  <span>Microphone</span>
                  <select
                    value={
                      radio.mic_index === null ? "" : String(radio.mic_index)
                    }
                    onChange={(event) =>
                      updateRadio({
                        mic_index:
                          event.target.value === ""
                            ? null
                            : Number(event.target.value),
                      })
                    }
                  >
                    <option value="">System default</option>
                    {devices.map((device) => (
                      <option key={device.index} value={device.index}>
                        {device.name}
                        {device.is_default ? " (default)" : ""}
                      </option>
                    ))}
                  </select>
                </label>
              </>
            )}
          </div>
        )}
      </div>
    </>
  );
}
