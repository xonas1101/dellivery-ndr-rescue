"use client";

import Link from "next/link";
import { useEffect, useRef } from "react";
import { reasonLabel } from "@/lib/format";
import type { ConversationDetail } from "@/lib/types";
import { ControlBadge, LangTag, StateBadge } from "./Badges";
import { Bubble } from "./Bubble";
import { Button } from "./Button";
import { Icon } from "./Icon";
import { EmptyState, ErrorState, LoadingRows } from "./StateViews";

export function ThreadPane({
  detail,
  loading,
  error,
  onRetry,
  highlightId,
  backHref,
  onToggleTrace,
  traceOpen,
}: {
  detail: ConversationDetail | null;
  loading: boolean;
  error: string | null;
  onRetry: () => void;
  highlightId: number | null;
  backHref: string;
  onToggleTrace: () => void;
  traceOpen: boolean;
}) {
  const endRef = useRef<HTMLDivElement>(null);
  const id = detail?.summary.id;

  // New conversation: show its latest messages, as a desk agent expects.
  useEffect(() => {
    endRef.current?.scrollIntoView({ block: "end" });
  }, [id]);

  if (error) {
    return (
      <section className="pane pane--thread" aria-label="Conversation" id="thread">
        <ErrorState title="This conversation did not load." onRetry={onRetry}>
          {error}
        </ErrorState>
      </section>
    );
  }
  if (!detail) {
    return (
      <section className="pane pane--thread" aria-label="Conversation" id="thread">
        {loading ? (
          <LoadingRows rows={4} label="Loading the conversation" />
        ) : (
          <EmptyState title="Pick a conversation from the queue.">
            Conversations that need a human are at the top. Use the arrow keys or j and k to move through the queue.
          </EmptyState>
        )}
      </section>
    );
  }

  const s = detail.summary;
  const held = !!s.taken_over_by;
  return (
    <section className="pane pane--thread" aria-labelledby="thread-title" id="thread">
      <header className="thread__head">
        <Link href={backHref} className="btn btn--quiet btn--sm thread__back">
          <Icon name="back" /> Queue
        </Link>
        <div className="thread__id">
          <h2 id="thread-title" className="thread__awb ident">
            {s.awb}
          </h2>
          <span className="thread__sub">
            {s.brand}
            <span className="sep" aria-hidden="true" />
            {reasonLabel(s.reason_code)}
          </span>
        </div>
        <div className="thread__badges">
          <StateBadge state={s.state} />
          <LangTag lang={s.language} />
        </div>
        <Button variant="quiet" size="sm" className="thread__trace-toggle" aria-expanded={traceOpen} aria-controls="trace" onClick={onToggleTrace}>
          <Icon name="trace" /> Decision trace
        </Button>
      </header>

      <div className={`control-strip control-strip--${held ? "ops" : s.state === "HANDOFF" ? "waiting" : s.state === "CLOSED" ? "closed" : "agent"}`}>
        <ControlBadge takenOverBy={s.taken_over_by} state={s.state} />
        <span className="control-strip__note">
          {held
            ? "The agent is paused and sends nothing until this conversation is handed back."
            : s.state === "HANDOFF"
              ? "Nobody has taken this over. The agent sends holding replies only and makes no writes."
              : s.state === "CLOSED"
                ? "The customer opted out or the conversation was closed for abuse."
                : "The agent answers the customer. Take over to reply yourself."}
        </span>
      </div>

      <div className="thread__scroll" tabIndex={0} aria-label="Messages">
        <ol className="messages">
          {detail.messages.map((m) => (
            <Bubble key={m.id} message={m} highlighted={m.id === highlightId} />
          ))}
        </ol>
        <div ref={endRef} />
      </div>

      <form className={`composer ${held ? "composer--ops" : ""}`} onSubmit={(e) => e.preventDefault()} aria-label="Reply as ops">
        {held ? (
          <>
            <label htmlFor="composer-text" className="sr-only">
              Reply to the customer as {s.taken_over_by}
            </label>
            <textarea id="composer-text" className="input input--area composer__text" rows={2} placeholder={`Reply as ${s.taken_over_by}`} disabled aria-describedby="composer-note" />
            <div className="composer__actions">
              <span id="composer-note" className="composer__note">
                Sending connects with the console API (F-03).
              </span>
              <Button variant="secondary" size="sm" disabled>
                Hand back to agent
              </Button>
              <Button variant="ops" size="sm" type="submit" disabled>
                Send
              </Button>
            </div>
          </>
        ) : s.state === "CLOSED" ? (
          <div className="composer__actions">
            <span className="composer__note">This conversation is closed. Nothing more is sent to the customer.</span>
          </div>
        ) : (
          <div className="composer__actions">
            <span id="composer-note" className="composer__note">
              Taking over pauses the agent for this customer. Takeover connects with the console API (F-03).
            </span>
            <Button variant="ops" size="sm" disabled aria-describedby="composer-note">
              <Icon name="hand" /> Take over
            </Button>
          </div>
        )}
      </form>
    </section>
  );
}
