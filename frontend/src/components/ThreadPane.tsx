"use client";

import Link from "next/link";
import { useEffect, useMemo, useRef } from "react";
import { formatTimeIST, reasonLabel } from "@/lib/format";
import { describeEvent, isThreadMarker, mergeThread } from "@/lib/trace";
import type { Bundle } from "@/lib/liveApply";
import type { TimelineItem } from "@/lib/types";
import { ControlBadge, LangTag, StateBadge } from "./Badges";
import { Bubble } from "./Bubble";
import { Button } from "./Button";
import { Icon } from "./Icon";
import { EmptyState, ErrorState, LoadingRows } from "./StateViews";

export type ConversationBundle = Bundle;

export function ThreadPane({
  bundle,
  loading,
  error,
  onRetry,
  highlightId,
  backHref,
  onToggleTrace,
  traceOpen,
}: {
  bundle: ConversationBundle | null;
  loading: boolean;
  error: string | null;
  onRetry: () => void;
  highlightId: number | null;
  backHref: string;
  onToggleTrace: () => void;
  traceOpen: boolean;
}) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const id = bundle?.detail.id;
  const count = bundle?.messages.length ?? 0;

  const entries = useMemo(
    () => (bundle ? mergeThread(bundle.messages, bundle.timeline.filter((e) => isThreadMarker(e.type))) : []),
    [bundle],
  );

  // New conversation: show its latest messages, as a desk agent expects. Only the message box
  // scrolls (scrollIntoView would also scroll the page).
  useEffect(() => {
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [id]);

  // A live message arrives: follow it only if the reader is already near the bottom.
  useEffect(() => {
    const el = scrollRef.current;
    if (el && el.scrollHeight - el.scrollTop - el.clientHeight < 160) el.scrollTop = el.scrollHeight;
  }, [count]);

  if (error) {
    return (
      <section className="pane pane--thread" aria-label="Conversation" id="thread">
        <ErrorState title="This conversation did not load." onRetry={onRetry}>
          {error}
        </ErrorState>
      </section>
    );
  }
  if (!bundle) {
    return (
      <section className="pane pane--thread" aria-label="Conversation" id="thread">
        {loading ? (
          <LoadingRows rows={4} label="Loading the conversation" />
        ) : (
          <EmptyState title="Pick a conversation from the queue.">
            Use the arrow keys or j and k to move through the queue, and Enter to open one.
          </EmptyState>
        )}
      </section>
    );
  }

  const s = bundle.detail;
  const held = !!s.taken_over_by;
  const readOnly = s.channel === "eval";
  return (
    <section className="pane pane--thread" aria-labelledby="thread-title" id="thread" aria-busy={loading || undefined}>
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
            {s.customer_initials ? (
              <>
                <span className="sep" aria-hidden="true" />
                <span title="Customer initials (the name is masked)">{s.customer_initials}</span>
              </>
            ) : null}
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
                ? "The customer opted out or the conversation was closed for abuse. Nothing more is sent."
                : "The agent answers the customer."}
        </span>
      </div>

      <div className="thread__scroll" tabIndex={0} aria-label="Messages" ref={scrollRef}>
        {entries.length === 0 ? (
          <p className="pane__placeholder">No messages yet.</p>
        ) : (
          <ol className="messages" aria-live="polite" aria-relevant="additions">
            {entries.map((x) =>
              x.kind === "message" ? (
                <Bubble key={`m${x.message.id}`} message={x.message} highlighted={x.message.id === highlightId} />
              ) : (
                <ThreadMarker key={`e${x.event.id}`} event={x.event} />
              ),
            )}
          </ol>
        )}
      </div>

      <div className="composer" role="group" aria-label="Desk actions">
        <div className="composer__actions">
          <span id="composer-note" className="composer__note">
            {readOnly
              ? "Organiser test conversation: read-only for the desk."
              : s.state === "CLOSED"
                ? "This conversation is closed. Nothing more is sent to the customer."
                : held
                  ? `${s.taken_over_by} holds this conversation. Replying and handing back are not enabled in this build yet.`
                  : "Taking over is not enabled in this build yet."}
          </span>
          {!readOnly && s.state !== "CLOSED" ? (
            held ? (
              <Button variant="secondary" size="sm" disabled aria-describedby="composer-note">
                Hand back to agent
              </Button>
            ) : (
              <Button variant="ops" size="sm" disabled aria-describedby="composer-note">
                <Icon name="hand" /> Take over
              </Button>
            )
          ) : null}
        </div>
      </div>
    </section>
  );
}

/** One-line marker for a decision that matters while reading the conversation. */
function ThreadMarker({ event }: { event: TimelineItem }) {
  const step = describeEvent(event);
  return (
    <li className={`marker marker--${step.tone}`}>
      <span className={`marker__dot marker__dot--${step.tone}`} aria-hidden="true" />
      <span className="marker__text">{step.title}</span>
      <time dateTime={event.created_at}>{formatTimeIST(event.created_at)}</time>
    </li>
  );
}
