type Props<Value extends string> = {
  label: string;
  value: Value;
  options: { value: Value; label: string }[];
  onChange: (value: Value) => void;
};

export function Segmented<Value extends string>({ label, value, options, onChange }: Props<Value>) {
  const position = options.findIndex((option) => option.value === value);
  return (
    <div className="segmented" role="group" aria-label={label} style={{ "--at": position, "--count": options.length }}>
      <i aria-hidden />
      {options.map((option) => (
        <button key={option.value} aria-pressed={option.value === value} onClick={() => onChange(option.value)}>
          {option.label}
        </button>
      ))}
    </div>
  );
}
