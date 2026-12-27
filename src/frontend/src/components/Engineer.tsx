import {
  memo,
  useEffect,
  useImperativeHandle,
  useRef,
  useState,
  type FormEvent,
  type Ref,
} from "react";
import {
  ApiError,
  ENGINEER_ERRORS,
  askEngineer,
  toggleRadioRecording,
  type Change,
  type EngineerDepth,
  type RadioState,
} from "../api";
import {
  SLIDERS,
  formatDifference,
  formatSlider,
  type Conditions,
  type Sliders,
} from "../setup";

type Message = {
  role: "driver" | "engineer";
  text: string;
  changes?: (Change & { from: number })[];
};

const EXAMPLES = [
  "The rear steps out on slow corner exits",
  "It does not turn in fast corners",
  "The front wheels lock under braking",
  "It is slow on the straights",
];

const RACE_EXAMPLES = [
  "When should I box?",
  "Where am I losing time or tyres?",
  "How is my battery looking?",
  "Is rain coming before my pit window?",
];

const SIZES = {
  small: "Small step",
  medium: "Medium step",
  large: "Large step",
};

const fullName = (change: Change) =>
  change.slider.includes("suspension")
    ? `${SLIDERS[change.slider].label} suspension`
    : change.slider.startsWith("diff")
      ? `Differential ${SLIDERS[change.slider].label.toLowerCase()}`
      : change.slider === "brake_pressure"
        ? "Brake pressure"
        : change.slider === "brake_bias"
          ? "Front brake bias"
          : change.slider.endsWith("_pressure")
            ? `${SLIDERS[change.slider].label} tyre pressure`
            : SLIDERS[change.slider].label;

/** Lets the track outline and setup panel talk to the engineer. */
export type EngineerHandle = {
  mentionCorner: (number: string) => void;
  ask: (message: string) => void;
};

type Props = {
  ref: Ref<EngineerHandle>;
  isRace?: boolean;
  depth?: EngineerDepth;
  trackNotes: string;
  conditions: Conditions;
  sliders: Sliders;
  useTelemetry: boolean;
  suggestions: Partial<Sliders>;
  radio?: RadioState | null;
  onSuggest: (changes: Change[]) => void;
  onQuotaExhausted?: () => void;
};

export const Engineer = memo(function Engineer(props: Props) {
  const {
    ref,
    isRace = false,
    depth = "fast",
    trackNotes,
    conditions,
    sliders,
    useTelemetry,
    suggestions,
    radio,
    onSuggest,
    onQuotaExhausted,
  } = props;
  const [messages, setMessages] = useState<Message[]>([]);
  const [draft, setDraft] = useState("");
  const [waiting, setWaiting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const list = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const latestSliders = useRef<Sliders | null>(sliders); // null once this conversation is closed
  const lastRadioExchangeId = useRef<number>(
    radio?.last_exchange?.exchange_id ?? 0,
  );

  useEffect(() => {
    latestSliders.current = sliders;
    return () => {
      latestSliders.current = null;
    };
  }, [sliders]);

  useEffect(() => {
    const exchange = radio?.last_exchange;
    if (!exchange || exchange.exchange_id <= lastRadioExchangeId.current)
      return;
    lastRadioExchangeId.current = exchange.exchange_id;
    if (
      exchange.version !== conditions.version ||
      exchange.track_id !== conditions.track_id ||
      exchange.mode !== conditions.mode
    ) {
      return;
    }
    const changes = exchange.changes.map((change) => ({
      ...change,
      from: exchange.setup_before[change.slider],
    }));
    setMessages((current) => [
      ...current,
      { role: "driver", text: exchange.transcript },
      { role: "engineer", text: exchange.reply, changes },
    ]);
    setError(null);
    const current = latestSliders.current;
    const usable = changes.filter(
      (change) => current?.[change.slider] === change.from,
    );
    if (usable.length) onSuggest(usable);
  }, [
    radio?.last_exchange,
    conditions.version,
    conditions.track_id,
    conditions.mode,
    onSuggest,
  ]);

  useEffect(() => {
    list.current?.scrollTo({
      top: list.current.scrollHeight,
      behavior: "smooth",
    });
  }, [messages, waiting, error, radio?.pending_transcript, radio?.status]);

  useImperativeHandle(ref, () => ({
    mentionCorner(number) {
      setDraft((text) =>
        text.trim()
          ? `${text.trimEnd()} in turn ${number} `
          : `In turn ${number} `,
      );
      input.current?.focus();
    },
    ask(message) {
      void sendText(message);
    },
  }));

  async function sendText(rawText: string) {
    const text = rawText.trim();
    if (!text || waiting) return;
    const history: Message[] = [...messages, { role: "driver", text }];
    setMessages(history);
    if (rawText === draft) setDraft("");
    setError(null);
    setWaiting(true);
    try {
      const sent = history.slice(-19).map(({ role, text, changes }) => ({
        role,
        text: (
          text +
          (changes ?? [])
            .map(
              (change) =>
                ` [${change.slider}: ${change.value}${sliders[change.slider] === change.value ? ", set" : ", not set"}]`,
            )
            .join("")
        ).slice(0, 2000),
      }));
      const reply = await askEngineer(
        conditions,
        sliders,
        sent,
        useTelemetry,
        depth,
      );
      const changes = reply.changes.map((change) => ({
        ...change,
        from: sliders[change.slider],
      }));
      setMessages([
        ...history,
        { role: "engineer", text: reply.reply, changes },
      ]);
      // The setup may have changed during the wait, and then these values are not for it.
      const current = latestSliders.current;
      const usable = changes.filter(
        (change) => current?.[change.slider] === change.from,
      );
      if (usable.length) onSuggest(usable);
    } catch (problem) {
      setMessages(messages);
      if (rawText === draft) setDraft(text);
      const code = (problem as ApiError).message;
      setError(ENGINEER_ERRORS[code] ?? ENGINEER_ERRORS.failed);
      if (code === "rate_limited") onQuotaExhausted?.();
    } finally {
      setWaiting(false);
    }
  }

  function send(event: FormEvent) {
    event.preventDefault();
    void sendText(draft);
  }

  const lastWithChanges = messages.findLastIndex(
    (message) => message.changes?.length,
  );
  const hasPending = Object.entries(suggestions).some(
    ([name, value]) => sliders[name as keyof Sliders] !== value,
  );

  const radioError = radio?.error
    ? (ENGINEER_ERRORS[radio.error] ?? ENGINEER_ERRORS.failed)
    : null;

  return (
    <section className="panel engineer" aria-labelledby="engineer-title">
      <h2 id="engineer-title">Engineer</h2>
      <div className="messages" ref={list} aria-live="polite">
        {messages.length === 0 && !waiting && !radio?.pending_transcript && (
          <div className="examples">
            {trackNotes && !isRace && <p>{trackNotes}</p>}
            <p>{isRace ? "Ask pit wall" : "How does the car feel?"}</p>
            {(isRace ? RACE_EXAMPLES : EXAMPLES).map((example) => (
              <button
                key={example}
                onClick={() => {
                  setDraft(example);
                  input.current?.focus();
                }}
              >
                {example}
              </button>
            ))}
          </div>
        )}
        {messages.map((message, index) => (
          <div key={index} className="message" data-role={message.role}>
            <p>{message.text}</p>
            {!!message.changes?.length && (
              <>
                <ul>
                  {message.changes.map((change) => (
                    <li key={change.slider}>
                      <strong>{fullName(change)}</strong>
                      <span className="change-values">
                        <small>
                          {formatSlider(change.slider, change.from)} to{" "}
                          {formatSlider(change.slider, change.value)}
                        </small>
                        {formatDifference(
                          change.slider,
                          change.from,
                          change.value,
                        )}
                      </span>
                      <small>
                        {SIZES[change.size]}. {change.reason}
                      </small>
                    </li>
                  ))}
                </ul>
                {index === lastWithChanges && (
                  <button
                    className="dismiss"
                    data-visible={hasPending}
                    onClick={() => onSuggest([])}
                  >
                    Clear suggestions
                  </button>
                )}
              </>
            )}
          </div>
        ))}
        {radio?.pending_transcript && (
          <div className="message" data-role="driver">
            <p>{radio.pending_transcript}</p>
          </div>
        )}
        {(waiting ||
          (radio?.status === "thinking" && !!radio?.pending_transcript)) && (
          <p className="message waiting" data-role="engineer">
            We are checking...
          </p>
        )}
        {(error || radioError) && (
          <p className="error" role="alert">
            {error ?? radioError}
          </p>
        )}
      </div>
      <form className="chat-form" onSubmit={send}>
        <textarea
          ref={input}
          rows={1}
          value={draft}
          maxLength={1500}
          aria-label="Message to the engineer"
          placeholder={
            isRace
              ? "Ask about tyres, pit window, rain, or battery"
              : "Describe the issue and turn"
          }
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) =>
            event.key === "Enter" && !event.shiftKey && send(event)
          }
        />
        <button
          type="button"
          className="mic-button"
          data-recording={radio?.status === "recording"}
          disabled={
            waiting ||
            radio?.status === "thinking" ||
            radio?.status === "speaking"
          }
          aria-label={
            radio?.status === "recording"
              ? "Stop recording and send"
              : "Click to talk"
          }
          title={
            radio?.status === "recording" ? "Stop and send" : "Click to talk"
          }
          onClick={() => toggleRadioRecording().catch(() => {})}
        >
          {radio?.status === "recording" ? (
            <svg viewBox="0 0 24 24" aria-hidden>
              <rect
                x="6"
                y="6"
                width="12"
                height="12"
                rx="2"
                fill="currentColor"
                stroke="none"
              />
            </svg>
          ) : (
            <svg viewBox="0 0 24 24" aria-hidden>
              <rect x="9" y="3" width="6" height="11" rx="3" />
              <path d="M5 11a7 7 0 0 0 14 0" />
              <path d="M12 18v3" />
            </svg>
          )}
        </button>
        <button className="main" disabled={waiting || !draft.trim()}>
          Send
        </button>
      </form>
    </section>
  );
});
