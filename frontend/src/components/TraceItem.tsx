import { formatTimeIST, shortKey } from "@/lib/format";
import { describeEvent, type TraceTone } from "@/lib/trace";
import type { TimelineEvent } from "@/lib/types";

const TONE_WORD: Record<TraceTone, string> = {
  done: "Confirmed",
  pending: "Not confirmed",
  blocked: "Not written",
  failed: "Failed",
  human: "Human",
  info: "",
};

/** One stop on the decision-trace rail. The node's shape encodes the tone; the word repeats it. */
export function TraceItem({ event, onShowMessage }: { event: TimelineEvent; onShowMessage?: (id: number) => void }) {
  const step = describeEvent(event);
  return (
    <li className={`stop stop--${step.tone}`}>
      <span className="stop__node" aria-hidden="true" />
      <div className="stop__head">
        <span className="stop__title">{step.title}</span>
        <time className="stop__time" dateTime={event.created_at}>
          {formatTimeIST(event.created_at)}
        </time>
      </div>
      {(step.toneWord ?? TONE_WORD[step.tone]) ? (
        <span className={`stop__tone stop__tone--${step.tone}`}>{step.toneWord ?? TONE_WORD[step.tone]}</span>
      ) : null}
      {step.fields.length ? (
        <dl className="stop__fields">
          {step.fields.map((f) => (
            <div key={f.label} className="stop__field">
              <dt>{f.label}</dt>
              <dd className={f.code ? "ident" : undefined} title={f.full}>
                {f.code ? shortKey(f.value, 12, 6) : f.value}
              </dd>
            </div>
          ))}
        </dl>
      ) : null}
      {step.messageId != null && onShowMessage ? (
        <button type="button" className="linkish stop__msg" onClick={() => onShowMessage(step.messageId!)}>
          Show message
        </button>
      ) : null}
    </li>
  );
}
