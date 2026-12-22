import type { LiveMode, LiveStatus } from "@/lib/api/live";
import { LANGUAGE_LABEL, LANGUAGE_SHORT } from "@/lib/format";
import { STATE_DESCRIPTION, STATE_LABEL, type SlaStatus } from "@/lib/sla";
import type { ConversationState, Language } from "@/lib/types";

const STATE_TONE: Record<ConversationState, string> = {
  OPENED: "quiet",
  COLLECTING: "agent",
  AWAITING_CONFIRMATION: "pending",
  RESOLVED: "done",
  HANDOFF: "human",
  CLOSED: "quiet",
};

/** Conversation state: a shape glyph + a word, so colour is never the only signal. */
export function StateBadge({ state }: { state: ConversationState }) {
  return (
    <span className={`badge badge--${STATE_TONE[state]}`} title={STATE_DESCRIPTION[state]}>
      <span className={`glyph glyph--${STATE_TONE[state]}`} aria-hidden="true" />
      {STATE_LABEL[state]}
    </span>
  );
}

export function SlaBadge({ sla }: { sla: SlaStatus }) {
  return (
    <span className={`sla sla--${sla.tone}`} title={sla.description}>
      <span className="sr-only">{sla.description}</span>
      <span aria-hidden="true">{sla.label}</span>
    </span>
  );
}

export function LangTag({ lang }: { lang: Language }) {
  return (
    <span className="langtag" title={LANGUAGE_LABEL[lang]}>
      <span aria-hidden="true">{LANGUAGE_SHORT[lang]}</span>
      <span className="sr-only">{LANGUAGE_LABEL[lang]}</span>
    </span>
  );
}

/** Who is in control of the conversation. */
export function ControlBadge({ takenOverBy, state, paused = false }: { takenOverBy: string | null; state?: ConversationState; paused?: boolean }) {
  if (paused && !takenOverBy)
    return (
      <span className="control control--ops">
        <span className="glyph glyph--human" aria-hidden="true" />
        Agent paused, nobody named
      </span>
    );
  if (takenOverBy)
    return (
      <span className="control control--ops">
        <span className="glyph glyph--human" aria-hidden="true" />
        {takenOverBy} has control
      </span>
    );
  if (state === "HANDOFF")
    return (
      <span className="control control--waiting">
        <span className="glyph glyph--quiet" aria-hidden="true" />
        Waiting for the desk
      </span>
    );
  if (state === "CLOSED")
    return (
      <span className="control control--closed">
        <span className="glyph glyph--quiet" aria-hidden="true" />
        Closed, no messages go out
      </span>
    );
  return (
    <span className="control control--agent">
      <span className="glyph glyph--agent" aria-hidden="true" />
      Agent replying
    </span>
  );
}

const LIVE_TEXT: Record<LiveMode, string> = {
  off: "Updates off",
  connecting: "Connecting",
  live: "Live",
  reconnecting: "Reconnecting",
  polling: "Polling every 3 s",
};

const LIVE_DESC: Record<LiveMode, string> = {
  off: "Live updates are off. Reload to see new messages.",
  connecting: "Opening the live stream.",
  live: "New messages and events arrive as they happen.",
  reconnecting: "The live stream dropped; reconnecting from the last event received.",
  polling: "The live stream kept failing, so the console asks for changes every 3 seconds.",
};

/** Connection state of the live feed (C7). Shape + word, never colour alone. */
export function LiveBadge({ status }: { status: LiveStatus }) {
  const tone = status.error ? "breach" : status.mode === "live" ? "done" : status.mode === "off" ? "quiet" : "pending";
  const text = status.error ? "Updates failing, retrying" : LIVE_TEXT[status.mode];
  return (
    <span className={`live live--${tone}`} title={LIVE_DESC[status.mode]} role="status">
      <span className={`glyph glyph--${tone === "breach" ? "human" : tone}`} aria-hidden="true" />
      {text}
    </span>
  );
}
