"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";
import { CHAOS_LEVELS, chaosLabel, remindDisabled, secondsLeft, withoutWait, type Cooldown, type RemindState } from "@/lib/demoChat";
import { LANGUAGE_LABEL, formatTimeIST, reasonLabel } from "@/lib/format";
import type { DemoConfig, Language } from "@/lib/types";
import { Button } from "./Button";
import { Select, TextInput } from "./Field";

export interface CreateInput {
  reason_code: string;
  language: Language;
  customer_name: string;
}

/**
 * The demo operator's controls: make a fresh sandbox NDR, set chaos, run the non-responder
 * follow-up, and see the pacing the server enforces. Every value shown comes from the server
 * (C8.1 config, C8.5 chaos, Retry-After headers); nothing here estimates the budget.
 */
export function DemoPanel({
  mode,
  config,
  configError,
  now,
  creating,
  createCooldown,
  createError,
  onCreate,
  chaosRate,
  chaosBusy,
  chaosError,
  onChaos,
  hasConversation,
  awb,
  consoleLink,
  control,
  remind,
  onRemind,
  turnCooldown,
}: {
  mode: "http" | "mock";
  config: DemoConfig | null;
  configError: string | null;
  now: number;
  creating: boolean;
  createCooldown: Cooldown | null;
  createError: string | null;
  onCreate: (input: CreateInput) => void;
  chaosRate: number | null;
  chaosBusy: boolean;
  chaosError: string | null;
  onChaos: (rate: number) => void;
  hasConversation: boolean;
  awb: string | null;
  consoleLink: string | null;
  /** Who is in control of the open conversation. */
  control: { paused: boolean; by: string | null; state: string } | null;
  remind: RemindState;
  onRemind: () => void;
  turnCooldown: Cooldown | null;
}) {
  const [reason, setReason] = useState("CUSTOMER_NOT_REACHABLE");
  const [language, setLanguage] = useState<Language>("hi");
  const [name, setName] = useState("");
  const createWait = secondsLeft(createCooldown, now);
  const turnWait = secondsLeft(turnCooldown, now);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (creating || createWait > 0 || !config) return;
    onCreate({ reason_code: reason, language, customer_name: name });
  };

  return (
    <aside className="demopanel" aria-labelledby="demo-title">
      <h1 id="demo-title" className="demopanel__title">
        Customer demo
      </h1>
      <p className="demopanel__lede">
        {mode === "mock"
          ? "Sample mode: the demo runs in this page on sample data. No server, no TMS."
          : "Play the customer on a fresh TMS sandbox NDR. The agent, the write-back and the trace are the real ones."}
      </p>

      {configError ? (
        <div className="deskalert" role="alert">
          <p className="deskalert__title">Demo unavailable</p>
          <p className="deskalert__body">{configError}</p>
        </div>
      ) : null}

      <section className="demopanel__sec" aria-labelledby="demo-new">
        <h2 id="demo-new" className="demopanel__h">
          New sandbox NDR
        </h2>
        <form className="demopanel__form" onSubmit={submit}>
          <Select
            label="NDR reason"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            options={(config?.reason_codes ?? [reason]).map((r) => ({ value: r, label: reasonLabel(r) }))}
            disabled={!config}
          />
          <Select
            label="Customer language"
            value={language}
            onChange={(e) => setLanguage(e.target.value as Language)}
            options={(config?.languages ?? [language]).map((l) => ({ value: l, label: LANGUAGE_LABEL[l] ?? l }))}
            disabled={!config}
          />
          <TextInput
            label="Customer name (optional)"
            hint="Made-up names only: letters and spaces, up to 40. Default: Demo Customer."
            value={name}
            maxLength={40}
            onChange={(e) => setName(e.target.value)}
            autoComplete="off"
            disabled={!config}
          />
          <Button type="submit" variant="primary" disabled={!config || creating || createWait > 0}>
            {creating ? "Creating…" : createWait > 0 ? `Create sandbox NDR (wait ${createWait} s)` : "Create sandbox NDR"}
          </Button>
          {createError ? (
            <p className="demopanel__err" role="alert">
              {createError}
            </p>
          ) : null}
        </form>
      </section>

      <section className="demopanel__sec" aria-labelledby="demo-pace">
        <h2 id="demo-pace" className="demopanel__h">
          Pacing on the sandbox key
        </h2>
        {config ? (
          <dl className="demopanel__facts">
            <div>
              <dt>New NDR</dt>
              <dd>one every {config.min_interval_s} s</dd>
            </div>
            <div>
              <dt>Demo budget</dt>
              <dd>
                {config.budget_per_min} TMS requests per rolling minute. A new NDR reserves 2, a customer turn reserves 4.
              </dd>
            </div>
          </dl>
        ) : (
          <p className="demopanel__muted">Loading the server’s limits…</p>
        )}
        <p className="demopanel__pace" role="status" aria-live="polite">
          {createWait > 0 || turnWait > 0
            ? [
                createWait > 0
                  ? createCooldown?.code === "min_interval"
                    ? `Next new NDR in ${createWait} s (the server’s ${config?.min_interval_s ?? ""} s interval).`
                    : `The server asked us to wait (Retry-After): new NDR in ${createWait} s.`
                  : null,
                turnWait > 0 ? `The server asked us to wait (Retry-After): next customer turn in ${turnWait} s.` : null,
              ]
                .filter(Boolean)
                .join(" ")
            : "No wait requested by the server."}
        </p>
      </section>

      <section className="demopanel__sec" aria-labelledby="demo-chaos">
        <h2 id="demo-chaos" className="demopanel__h">
          Chaos: lose write responses
        </h2>
        <p className="demopanel__muted">
          The TMS takes the write, then its answer is dropped. The agent must recover with the same idempotency key, without a
          second booking. Demo conversations only.
        </p>
        <fieldset className="segmented" aria-label="Lost response rate" disabled={chaosRate == null || chaosBusy}>
          {CHAOS_LEVELS.map((l) => (
            <label key={l.rate} className={`segmented__item ${chaosRate === l.rate ? "is-on" : ""}`}>
              <input
                type="radio"
                name="chaos"
                className="sr-only"
                checked={chaosRate === l.rate}
                onChange={() => onChaos(l.rate)}
              />
              {l.label}
            </label>
          ))}
        </fieldset>
        <p className="demopanel__muted" role="status">
          {chaosRate == null ? "Reading the server’s setting…" : `Server setting: ${chaosLabel(chaosRate)} (${chaosRate}). Resets when the server restarts.`}
        </p>
        {chaosError ? (
          <p className="demopanel__err" role="alert">
            {chaosError}
          </p>
        ) : null}
      </section>

      <section className="demopanel__sec" aria-labelledby="demo-remind">
        <h2 id="demo-remind" className="demopanel__h">
          Non-responder follow-up
        </h2>
        <p className="demopanel__muted">
          Sends the real reminder for this conversation from the server, as a silent customer would get it. At most one per
          conversation.
        </p>
        <Button variant="secondary" disabled={!hasConversation || remindDisabled(remind, now)} onClick={onRemind}>
          {remind.kind === "sending" ? "Sending follow-up…" : "Send follow-up"}
        </Button>
        <RemindNote state={remind} now={now} />
      </section>

      {hasConversation ? (
        <section className="demopanel__sec" aria-labelledby="demo-conv">
          <h2 id="demo-conv" className="demopanel__h">
            This conversation
          </h2>
          <dl className="demopanel__facts">
            {awb ? (
              <div>
                <dt>AWB</dt>
                <dd className="ident">{awb}</dd>
              </div>
            ) : null}
            {control ? (
              <div>
                <dt>In control</dt>
                <dd className={control.paused ? "demopanel__ops" : undefined}>
                  {control.paused ? `${control.by ?? "The desk"} (person). The agent will not reply.` : "The agent"}
                </dd>
              </div>
            ) : null}
          </dl>
          {consoleLink ? (
            <Link href={consoleLink} className="linkish">
              Open in the console
            </Link>
          ) : null}
        </section>
      ) : null}
    </aside>
  );
}

function RemindNote({ state, now }: { state: RemindState; now: number }) {
  switch (state.kind) {
    case "sent":
      return (
        <p className="demopanel__ok" role="status">
          Follow-up sent at {formatTimeIST(state.at)}. The message in the chat is the server’s.
        </p>
      );
    case "already_sent":
      return (
        <p className="demopanel__notice" role="status">
          This conversation already had its follow-up. The server sends at most one.
        </p>
      );
    case "not_sent":
    case "not_available":
    case "error":
      return (
        <p className={state.kind === "error" ? "demopanel__err" : "demopanel__notice"} role="status">
          {state.message}
        </p>
      );
    case "retry": {
      const s = secondsLeft(state.cooldown, now);
      return (
        <p className="demopanel__notice" role="status">
          {s > 0 ? `${withoutWait(state.message)} Try again in ${s} s.` : withoutWait(state.message)}
        </p>
      );
    }
    default:
      return null;
  }
}
