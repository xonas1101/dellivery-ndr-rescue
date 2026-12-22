import { formatTimeIST, shortKey } from "@/lib/format";
import { CATEGORY_LABEL, actionName, chaosNote, describeEvent, payloadSummary, type TraceStep, type TraceTone, type WriteChain } from "@/lib/trace";
import type { TimelineCategory, TimelineItem } from "@/lib/types";
import { MaskedText } from "./MaskedText";

const TONE_WORD: Record<TraceTone, string> = {
  done: "Confirmed",
  pending: "Not confirmed",
  blocked: "Not written",
  failed: "Not confirmed",
  human: "Human",
  info: "",
};

const categoryLabel = (c: string) => CATEGORY_LABEL[c as TimelineCategory] ?? CATEGORY_LABEL.other;

function Fields({ step }: { step: TraceStep }) {
  if (!step.fields.length) return null;
  return (
    <dl className="stop__fields">
      {step.fields.map((f) => (
        <div key={f.label} className="stop__field">
          <dt>{f.label}</dt>
          <dd className={f.code ? "ident" : undefined} title={f.full}>
            {f.code ? shortKey(f.value, 12, 6) : <MaskedText text={f.value} />}
          </dd>
        </div>
      ))}
    </dl>
  );
}

/** One stop on the decision-trace rail. The node's shape encodes the tone; the word repeats it. */
export function TraceItem({ event, onShowMessage }: { event: TimelineItem; onShowMessage?: (id: number) => void }) {
  const step = describeEvent(event);
  const word = step.toneWord ?? TONE_WORD[step.tone];
  return (
    <li className={`stop stop--${step.tone}`}>
      <span className="stop__node" aria-hidden="true" />
      <div className="stop__head">
        <span className="stop__title">{step.title}</span>
        <time className="stop__time" dateTime={event.created_at}>
          {formatTimeIST(event.created_at)}
        </time>
      </div>
      <span className="stop__cat">{categoryLabel(event.category)}</span>
      {word ? <span className={`stop__tone stop__tone--${step.tone}`}>{word}</span> : null}
      <Fields step={step} />
      {step.messageId != null && onShowMessage ? (
        <button type="button" className="linkish stop__msg" onClick={() => onShowMessage(step.messageId!)}>
          Show message
        </button>
      ) : null}
    </li>
  );
}

const CHAIN_TONE: Record<WriteChain["status"], TraceTone> = { done: "done", pending: "pending", failed: "failed", blocked: "blocked" };

const LANDED: Record<string, string> = { no: "nothing reached the TMS", unknown: "may have landed" };

/**
 * One write-back, all its events folded together by idempotency key (C6.6). The key is the
 * identity of the intent, so it heads the slip; the strip shows every status in order.
 * Only a succeeded/verified step makes the slip read as done.
 */
export function WriteChainItem({ chain }: { chain: WriteChain }) {
  const tone = CHAIN_TONE[chain.status];
  const summary = payloadSummary(chain.action, chain.payload);
  const hookFailed = chain.retryNotes.filter((n) => n.type === "retry_hook_failed");
  const applied = chain.retryNotes.some((n) => n.type === "retry_applied");
  const chaos = chaosNote(chain);
  return (
    <li className={`stop stop--${tone} stop--chain`}>
      <span className="stop__node" aria-hidden="true" />
      <div className="stop__head">
        <span className="stop__title">
          {actionName(chain.action)}
          {summary ? `: ${summary}` : ""}
        </span>
        <time className="stop__time" dateTime={chain.firstAt} title="When this write was first requested">
          {formatTimeIST(chain.firstAt)}
        </time>
      </div>
      <span className="stop__cat">Write-back</span>
      <span className={`stop__tone stop__tone--${tone}`}>{chain.statusWord}</span>
      <div className="slip">
        <p className="slip__key">
          <span className="slip__label">Key</span>
          <span className="ident" title={chain.key}>
            {shortKey(chain.key, 12, 6)}
          </span>
          {chain.opId != null ? <span className="slip__op">op #{chain.opId}</span> : null}
        </p>
        <ol className="slip__steps" aria-label="Status sequence">
          {chain.steps.map((s) => (
            <li key={s.eventId} className={`slip__step slip__step--${s.tone}`}>
              <span className={`slip__mark slip__mark--${s.tone}`} aria-hidden="true" />
              <span>{s.label}</span>
              <time dateTime={s.at}>{formatTimeIST(s.at)}</time>
            </li>
          ))}
        </ol>
        <dl className="stop__fields">
          {chain.attempts != null ? (
            <div className="stop__field">
              <dt>Attempts</dt>
              <dd>{chain.attempts}</dd>
            </div>
          ) : null}
          {chain.replayed ? (
            <div className="stop__field">
              <dt>Replay</dt>
              <dd>TMS answered with an idempotent replay (same key, one booking)</dd>
            </div>
          ) : null}
          {chaos ? (
            <div className="stop__field stop__field--chaos">
              <dt>Chaos</dt>
              <dd>{chaos}</dd>
            </div>
          ) : null}
          {chain.viaRetry ? (
            <div className="stop__field">
              <dt>By</dt>
              <dd>resumed by the retry job</dd>
            </div>
          ) : null}
          {chain.landed && chain.status !== "done" ? (
            <div className="stop__field">
              <dt>Landed</dt>
              <dd>{LANDED[chain.landed] ?? chain.landed}</dd>
            </div>
          ) : null}
          {chain.reason && chain.status !== "done" ? (
            <div className="stop__field">
              <dt>Why</dt>
              <dd>{chain.reason.replace(/_/g, " ")}</dd>
            </div>
          ) : null}
          {chain.lastError && chain.status !== "done" ? (
            <div className="stop__field">
              <dt>Error</dt>
              <dd>
                <MaskedText text={chain.lastError} />
              </dd>
            </div>
          ) : null}
          {applied ? (
            <div className="stop__field">
              <dt>Conversation</dt>
              <dd>updated by the retry job</dd>
            </div>
          ) : null}
        </dl>
        {hookFailed.length ? (
          <p className="slip__warn" role="note">
            <strong>Conversation not updated.</strong> The booking stands, but the conversation does not know about it
            {hookFailed.length > 1 ? ` (${hookFailed.length} failed tries)` : ""}. Reference{" "}
            <span className="ident">{String(hookFailed[hookFailed.length - 1]!.detail.error_id ?? "unknown")}</span>.
          </p>
        ) : null}
      </div>
    </li>
  );
}
