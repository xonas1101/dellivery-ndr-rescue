"use client";

import { useEffect, useId, useState, type RefObject } from "react";
import { MAX_OPS_TEXT, draftProblem, warningText, type DeskState, type DeskView } from "@/lib/desk";
import { Button } from "./Button";
import { Icon } from "./Icon";

/**
 * The bottom of the thread: takeover / hand-back and, only while taken over, the ops composer.
 * Nothing here is shown as done until the server answered: buttons say "Taking over…" while
 * a request is in flight, and the thread and control strip change only from the response.
 */
export function DeskPanel({
  view,
  desk,
  onAsk,
  onSend,
  onRetry,
  onDismiss,
  composerRef,
  actionRef,
}: {
  view: DeskView;
  desk: DeskState;
  onAsk: (action: "takeover" | "hand_back") => void;
  /** Resolves true when the server stored the message (then the draft is cleared). */
  onSend: (text: string) => Promise<boolean>;
  onRetry: () => void;
  onDismiss: () => void;
  composerRef: RefObject<HTMLTextAreaElement | null>;
  /** The takeover or hand-back button, for focus after the dialog or an action. */
  actionRef: RefObject<HTMLButtonElement | null>;
}) {
  const [draft, setDraft] = useState("");
  const [touched, setTouched] = useState(false);
  const noteId = useId();
  const countId = useId();
  const errId = useId();
  const busy = desk.pending != null;

  if (view.readOnly) {
    return (
      <div className="composer" role="group" aria-label="Desk actions">
        <p className="composer__note composer__note--solo">{view.note}</p>
      </div>
    );
  }

  const problem = draftProblem(draft);
  const showProblem = touched && problem && draft.length > 0;
  const send = async () => {
    setTouched(true);
    if (problem || busy) return;
    const ok = await onSend(draft);
    if (ok) {
      setDraft("");
      setTouched(false);
    }
  };
  const sendError = desk.error?.action === "send" ? desk.error : null;
  const controlError = desk.error && desk.error.action !== "send" ? desk.error : null;
  const over = draft.length > MAX_OPS_TEXT;

  return (
    <div className={`composer ${view.composer !== "hidden" ? "composer--ops" : ""}`} role="group" aria-label="Desk actions">
      {controlError ? <DeskAlert error={controlError} onRetry={onRetry} onDismiss={onDismiss} /> : null}

      {view.composer !== "hidden" ? (
        <form
          className="composer__form"
          onSubmit={(e) => {
            e.preventDefault();
            void send();
          }}
        >
          <label htmlFor="ops-draft" className="sr-only">
            Reply to the customer as the desk
          </label>
          <textarea
            id="ops-draft"
            ref={composerRef}
            className="input input--area composer__input"
            rows={3}
            value={draft}
            placeholder={view.composer === "enabled" ? "Reply to the customer. Ctrl+Enter sends." : ""}
            disabled={view.composer === "disabled"}
            aria-invalid={showProblem || sendError ? true : undefined}
            aria-describedby={[noteId, countId, sendError ? errId : null].filter(Boolean).join(" ")}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
                e.preventDefault();
                void send();
              }
            }}
          />
          {sendError ? (
            <div id={errId}>
              <DeskAlert error={sendError} onRetry={onRetry} onDismiss={onDismiss} />
            </div>
          ) : null}
          {desk.sent ? <SentNotice sent={desk.sent} onDismiss={onDismiss} /> : null}
          <div className="composer__actions">
            <span id={noteId} className="composer__note">
              {showProblem ? <span className="composer__problem">{problem}</span> : view.note}
            </span>
            <span id={countId} className={`composer__count ${over ? "is-over" : ""}`} aria-live={over ? "polite" : "off"}>
              <span className="sr-only">Characters used: </span>
              {draft.length.toLocaleString("en-IN")}/{MAX_OPS_TEXT.toLocaleString("en-IN")}
            </span>
            {view.canHandBack ? (
              <Button variant="secondary" size="sm" ref={actionRef} disabled={busy} onClick={() => onAsk("hand_back")}>
                {desk.pending === "hand_back" ? "Handing back…" : "Hand back to agent"}
              </Button>
            ) : null}
            {view.composer === "enabled" ? (
              <Button type="submit" variant="ops" size="sm" disabled={busy || !draft.trim() || over} aria-disabled={busy || undefined}>
                {desk.pending === "send" ? "Sending…" : "Send"}
              </Button>
            ) : null}
          </div>
        </form>
      ) : (
        <div className="composer__actions">
          <span id={noteId} className="composer__note">
            {view.note}
          </span>
          {view.canTakeOver ? (
            <Button variant="ops" size="sm" ref={actionRef} disabled={busy} aria-describedby={noteId} onClick={() => onAsk("takeover")}>
              <Icon name="hand" /> {desk.pending === "takeover" ? "Taking over…" : "Take over"}
            </Button>
          ) : null}
        </div>
      )}
    </div>
  );
}

/** One error from a desk action: what happened, the reasons, a reference, a timed retry. */
function DeskAlert({ error, onRetry, onDismiss }: { error: NonNullable<DeskState["error"]>; onRetry: () => void; onDismiss: () => void }) {
  const { info, retryAt } = error;
  const remaining = useCountdown(retryAt);
  return (
    <div className="deskalert">
      <div role="alert">
        <p className="deskalert__title">{info.title}</p>
        <p className="deskalert__body">{info.body}</p>
        {info.reasons.length ? (
          <p className="deskalert__reasons">
            Flagged: {info.reasons.map((r, i) => (
              <span key={`${r}-${i}`} className="deskalert__reason">
                {r}
              </span>
            ))}
          </p>
        ) : null}
        {info.errorId ? (
          <p className="deskalert__ref">
            Reference <span className="ident">{info.errorId}</span>
          </p>
        ) : null}
      </div>
      <div className="deskalert__actions">
        {info.retryable && error.action !== "send" ? (
          <Button variant="secondary" size="sm" disabled={remaining > 0} onClick={onRetry}>
            <Icon name="retry" /> {remaining > 0 ? `Try again in ${remaining} s` : "Try again"}
          </Button>
        ) : null}
        <Button variant="quiet" size="sm" onClick={onDismiss}>
          Dismiss
        </Button>
      </div>
    </div>
  );
}

function SentNotice({ sent, onDismiss }: { sent: NonNullable<DeskState["sent"]>; onDismiss: () => void }) {
  return (
    <div className={`sentnote ${sent.warnings.length ? "sentnote--warn" : ""}`} role="status">
      <p>
        {sent.delivered ? "Sent to the customer." : "Saved to the thread, not delivered: this conversation has no live customer channel."}
      </p>
      {sent.warnings.map((w) => (
        <p key={w} className="sentnote__warn">
          {warningText(w)}
        </p>
      ))}
      <Button variant="quiet" size="sm" onClick={onDismiss} aria-label="Dismiss send result">
        <Icon name="close" />
      </Button>
    </div>
  );
}

/** Whole seconds until `at` (ms epoch), ticking each second; 0 when null or passed. */
function useCountdown(at: number | null): number {
  const calc = () => (at == null ? 0 : Math.max(0, Math.ceil((at - Date.now()) / 1000)));
  const [left, setLeft] = useState(calc);
  useEffect(() => {
    setLeft(calc());
    if (at == null) return;
    const t = setInterval(() => {
      const v = calc();
      setLeft(v);
      if (v <= 0) clearInterval(t);
    }, 250);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [at]);
  return left;
}
