"use client";

import { MOCK_CONVERSATIONS, MOCK_NOW } from "@/lib/mock/data";
import { slaStatus } from "@/lib/sla";
import { STATES, type TimelineEvent } from "@/lib/types";
import { ControlBadge, LangTag, SlaBadge, StateBadge } from "./Badges";
import { Bubble } from "./Bubble";
import { Button } from "./Button";
import { Checkbox, Select, TextInput } from "./Field";
import { EmptyState, ErrorState, LoadingRows } from "./StateViews";
import { TraceItem } from "./TraceItem";

const SWATCHES = [
  ["--bg", "Desk"],
  ["--surface", "Pane"],
  ["--raised", "Raised"],
  ["--line", "Rule"],
  ["--ink", "Ink"],
  ["--ink-2", "Ink, secondary"],
  ["--ink-3", "Ink, tertiary"],
  ["--agent", "Agent"],
  ["--agent-weak", "Agent, weak"],
  ["--ops", "Ops (human)"],
  ["--ops-weak", "Ops, weak"],
  ["--done", "Confirmed write"],
  ["--pending", "Not confirmed"],
  ["--warn", "SLA warning"],
  ["--breach", "SLA breach, failure"],
  ["--focus", "Focus ring"],
] as const;

const at = (min: number) => new Date(MOCK_NOW - min * 60_000).toISOString();
const ev = (id: number, type: TimelineEvent["type"], detail: Record<string, unknown>): TimelineEvent => ({ id, type, created_at: at(10), detail });
const KEY = "ndr-9c41e0a7d3b2f6158e4a0c9d7b3e21f6a8c5d0e9b7f4a2c1d6e3b8a9f0c4e1d7";
const TRACE_SAMPLES: TimelineEvent[] = [
  ev(1, "writeback_requested", { action: "reattempt", payload: { date: "2026-12-24", slot: "morning" }, idempotency_key: KEY }),
  ev(2, "writeback_unconfirmed", { action: "reattempt", payload: { date: "2026-12-24", slot: "morning" }, idempotency_key: KEY, attempts: 3, error: "HTTP 500", deadline_s: 25, reason: "deadline", op_id: 7, landed: "unknown" }),
  ev(3, "writeback_verified", { action: "reattempt", payload: { date: "2026-12-24", slot: "morning" }, idempotency_key: KEY, attempts: 2, error: "ReadTimeout" }),
  ev(4, "writeback_blocked", { action: "reattempt", payload: { date: "2026-12-25", slot: "evening" }, reason: "tms_has_reattempt", existing_op: null, tms_booking: { date: "2026-12-24", slot: "morning", count: 1 } }),
  ev(5, "writeback_failed", { action: "address", payload: { city: "Pune", pincode: "4110••" }, idempotency_key: KEY, attempts: 4, error: "HTTP 503", landed: "unknown" }),
  ev(6, "takeover", { by: "Fatima K." }),
  ev(7, "slot_checked", { date: "2026-12-27", slot: "morning", result: "sunday", alternative: { date: "2026-12-28", slot: "morning" } }),
];

export function DesignSystem() {
  const samples = MOCK_CONVERSATIONS.slice(0, 4);
  return (
    <div className="ds">
      <section className="ds__section" aria-labelledby="ds-colour">
        <h2 id="ds-colour" className="ds__h">Colour</h2>
        <p className="ds__p">One set of tokens drives light and dark. Status colour always comes with a shape and a word.</p>
        <ul className="swatches">
          {SWATCHES.map(([v, name]) => (
            <li key={v} className="swatch">
              <span className="swatch__chip" style={{ background: `var(${v})` }} />
              <span className="swatch__name">{name}</span>
              <code className="swatch__var">{v}</code>
            </li>
          ))}
        </ul>
      </section>

      <section className="ds__section" aria-labelledby="ds-type">
        <h2 id="ds-type" className="ds__h">Type</h2>
        <p className="ds__p">
          Noto Sans, Noto Sans Devanagari and Noto Sans Tamil, self-hosted. The width axis gives the condensed cut used for
          AWBs and keys.
        </p>
        <div className="typescale">
          <p className="ds__t20">Re-attempt booked for Thu 24 Dec, morning</p>
          <p className="ds__t16">Pane title, 16 px</p>
          <p className="ds__t14">Message text, 14 px. The agent confirms back with a calendar date before any write.</p>
          <p>Interface text, 13 px. Dense rows, filters and labels.</p>
          <p className="ds__t12">Meta, 12 px. Times in IST.</p>
          <p className="ident ds__t16">DLVSA4B21907 ndr-9c41e0a7…c4e1d7</p>
          <p lang="hi" className="ds__t14">दोबारा डिलीवरी: गुरुवार, 24 दिसंबर, सुबह। सही है?</p>
          <p lang="hi-Latn" className="ds__t14">Dobara delivery: Guruvaar, 24 Dec, subah. Sahi hai?</p>
          <p lang="ta" className="ds__t14">மீண்டும் டெலிவரி: வியாழன், 24 டிசம்பர், காலை. சரியா?</p>
        </div>
      </section>

      <section className="ds__section" aria-labelledby="ds-controls">
        <h2 id="ds-controls" className="ds__h">Controls</h2>
        <div className="ds__row">
          <Button variant="primary">Save filters</Button>
          <Button variant="secondary">Hand back to agent</Button>
          <Button variant="ops">Take over</Button>
          <Button variant="quiet">Decision trace</Button>
          <Button variant="danger">Mark RTO</Button>
          <Button variant="primary" disabled>
            Sending
          </Button>
          <Button variant="secondary" size="sm">
            Small
          </Button>
        </div>
        <div className="ds__grid">
          <TextInput label="AWB" placeholder="DLVSA…" hint="Exact match." />
          <TextInput label="Pincode" defaultValue="41104" error="Pincodes have 6 digits." />
          <Select label="Language" options={[{ value: "", label: "Any" }, { value: "hi", label: "Hindi" }]} />
          <Checkbox label="SLA breached" />
        </div>
      </section>

      <section className="ds__section" aria-labelledby="ds-badges">
        <h2 id="ds-badges" className="ds__h">State, SLA and control</h2>
        <div className="ds__row">
          {STATES.map((s) => (
            <StateBadge key={s} state={s} />
          ))}
        </div>
        <div className="ds__row">
          {MOCK_CONVERSATIONS.slice(0, 8).map((c) => (
            <SlaBadge key={c.summary.id} sla={slaStatus(c.summary, MOCK_NOW)} />
          ))}
        </div>
        <div className="ds__row">
          <LangTag lang="en" />
          <LangTag lang="hi" />
          <LangTag lang="hinglish" />
          <LangTag lang="ta" />
          <ControlBadge takenOverBy={null} />
          <ControlBadge takenOverBy={null} state="HANDOFF" />
          <ControlBadge takenOverBy="Fatima K." />
        </div>
      </section>

      <section className="ds__section" aria-labelledby="ds-bubbles">
        <h2 id="ds-bubbles" className="ds__h">Messages</h2>
        <ol className="messages ds__messages">
          {samples.flatMap((c) => c.messages.slice(-2)).map((m) => (
            <Bubble key={m.id} message={m} />
          ))}
          <Bubble message={{ id: 1, role: "system", language: null, text: "Reminder scheduled", created_at: at(3) }} />
        </ol>
      </section>

      <section className="ds__section" aria-labelledby="ds-trace">
        <h2 id="ds-trace" className="ds__h">Decision trace</h2>
        <p className="ds__p">Only a succeeded or verified write gets the filled check. Unconfirmed stays pending.</p>
        <ol className="rail ds__rail">
          {TRACE_SAMPLES.map((e) => (
            <TraceItem key={e.id} event={e} />
          ))}
        </ol>
      </section>

      <section className="ds__section" aria-labelledby="ds-states">
        <h2 id="ds-states" className="ds__h">Empty, loading and error</h2>
        <div className="ds__states">
          <div className="ds__frame">
            <EmptyState title="Nothing matches these filters." action={<button type="button" className="linkish">Clear filters</button>}>
              The agent is working every other conversation.
            </EmptyState>
          </div>
          <div className="ds__frame">
            <LoadingRows rows={3} />
          </div>
          <div className="ds__frame">
            <ErrorState title="The queue did not load." onRetry={() => undefined}>
              The console API did not respond. Conversations are unchanged on the server.
            </ErrorState>
          </div>
        </div>
      </section>
    </div>
  );
}
