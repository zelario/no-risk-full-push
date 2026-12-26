import { useEffect, useRef, useState, type FormEvent } from "react";
import {
  ApiError,
  ENGINEER_ERRORS,
  addOtherTrack,
  type ChatMessage,
} from "../api";

type Props = {
  onBack: () => void;
  onFound: (trackId: string) => Promise<void>;
  onQuotaExhausted?: () => void;
};

/** A short conversation with the engineer to add a track that is not in the app. */
export function OtherTrack({ onBack, onFound, onQuotaExhausted }: Props) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [draft, setDraft] = useState("");
  const [waiting, setWaiting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const input = useRef<HTMLTextAreaElement>(null);

  useEffect(() => input.current?.focus(), [waiting]);

  async function send(event: FormEvent) {
    event.preventDefault();
    const text = draft.trim();
    if (!text || waiting) return;
    const history: ChatMessage[] = [...messages, { role: "driver", text }];
    setMessages(history);
    setDraft("");
    setError(null);
    setWaiting(true);
    try {
      const answer = await addOtherTrack(history.slice(-19));
      if (answer.track_id) await onFound(answer.track_id);
      else setMessages([...history, { role: "engineer", text: answer.reply }]);
    } catch (problem) {
      setMessages(messages);
      setDraft(text);
      const code = (problem as ApiError).message;
      setError(ENGINEER_ERRORS[code] ?? ENGINEER_ERRORS.failed);
      if (code === "rate_limited") onQuotaExhausted?.();
    } finally {
      setWaiting(false);
    }
  }

  return (
    <section className="other-track">
      <button className="text-button" onClick={onBack}>
        All tracks
      </button>
      <h2>Other track</h2>
      <p>
        Tell the engineer which track it is. If it is not a real one, describe
        its corners and straights.
      </p>
      <div className="messages" aria-live="polite">
        {messages.map((message, index) => (
          <div key={index} className="message" data-role={message.role}>
            <p>{message.text}</p>
          </div>
        ))}
        {waiting && (
          <p className="message waiting" data-role="engineer">
            Finding similar tracks
          </p>
        )}
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
      </div>
      <form className="chat-form" onSubmit={send}>
        <textarea
          ref={input}
          rows={1}
          value={draft}
          maxLength={1500}
          disabled={waiting}
          aria-label="Track name or description"
          placeholder="For example, Kyalami"
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) =>
            event.key === "Enter" && !event.shiftKey && send(event)
          }
        />
        <button className="main" disabled={waiting || !draft.trim()}>
          Send
        </button>
      </form>
    </section>
  );
}
