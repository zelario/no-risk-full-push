/** Small subtle info icon that explains a metric on hover or keyboard focus. */
export function InfoTip({
  label,
  text,
  align = "center",
}: {
  label: string;
  text: string;
  align?: "start" | "center" | "end";
}) {
  return (
    <span className="info-tip" data-align={align}>
      <button
        type="button"
        className="info-tip-btn"
        aria-label={`About ${label}`}
      >
        i
      </button>
      <span className="info-tip-pop" role="tooltip">
        {text}
      </span>
    </span>
  );
}
