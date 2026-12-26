import { memo, useRef } from "react";
import { useTween } from "../hooks";
import {
  SECTIONS,
  SLIDERS,
  formatDifference,
  formatSlider,
  type SliderName,
  type Sliders,
} from "../setup";

type RowProps = {
  name: SliderName;
  value: number;
  suggested: number | undefined;
  onChange: (name: SliderName, value: number) => void;
};

const SliderRow = memo(function SliderRow({
  name,
  value,
  suggested,
  onChange,
}: RowProps) {
  const { label, min, max, step } = SLIDERS[name];
  const [shown] = useTween([value], 260);
  const share = (number: number) => (number - min) / (max - min);
  const pending = suggested !== undefined && suggested !== value;
  // Kept after the slider gets there, so the badge fades out with its last text.
  const lastBadge = useRef("");
  if (pending) lastBadge.current = formatDifference(name, value, suggested);

  return (
    <label className="slider" data-changed={pending} data-pending={pending}>
      <span className="slider-label">{label}</span>
      <span
        className="slider-track"
        style={{
          "--value": share(shown),
          "--target": share(suggested ?? value),
        }}
      >
        <i className="slider-fill" />
        <i className="slider-target" />
        <i className="slider-thumb" />
        <input
          type="range"
          min={min}
          max={max}
          step={step}
          value={value}
          aria-valuetext={formatSlider(name, value)}
          onChange={(event) =>
            onChange(name, Number(Number(event.target.value).toFixed(2)))
          }
        />
      </span>
      <output className="slider-value">
        <span className="slider-note">
          <b aria-hidden={!pending} title="Suggested by the engineer">
            {lastBadge.current}
          </b>
        </span>
        {formatSlider(name, shown)}
      </output>
    </label>
  );
});

type Props = {
  sliders: Sliders;
  suggestions: Partial<Sliders>;
  onChange: (name: SliderName, value: number) => void;
  onAdapt?: (target: "race" | "wet") => void;
};

export const SetupSheet = memo(function SetupSheet({
  sliders,
  suggestions,
  onChange,
  onAdapt,
}: Props) {
  return (
    <div className="sheet">
      {SECTIONS.map((section, index) => (
        <section
          key={section.title}
          data-column={index === 3 ? "right" : undefined}
        >
          <h3>{section.title}</h3>
          {section.sliders.map((name) => (
            <SliderRow
              key={name}
              name={name}
              value={sliders[name]}
              suggested={suggestions[name]}
              onChange={onChange}
            />
          ))}
          {index === 2 && onAdapt && (
            <div className="adapt-block">
              <h3>Adapt setup</h3>
              <div className="adapt-buttons">
                <button type="button" onClick={() => onAdapt("race")}>
                  Race
                </button>
                <button type="button" onClick={() => onAdapt("wet")}>
                  Wet
                </button>
              </div>
            </div>
          )}
        </section>
      ))}
    </div>
  );
});
