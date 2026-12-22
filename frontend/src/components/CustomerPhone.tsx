"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { CHAT_COPY } from "@/lib/chatLabels";
import type { PendingBubble } from "@/lib/demoChat";
import { formatTimeIST, langTag } from "@/lib/format";
import type { Language, Message, SlotOption } from "@/lib/types";

const SENDING: Record<Language, string> = { en: "Sending", hi: "भेजा जा रहा है", hinglish: "Bhej rahe hain", ta: "அனுப்புகிறது" };
const NOT_SENT: Record<Language, string> = { en: "Not sent", hi: "नहीं भेजा गया", hinglish: "Nahi bheja gaya", ta: "அனுப்பப்படவில்லை" };

/**
 * What the customer sees, WhatsApp-style, in their script. Message text is rendered exactly as
 * the server returned it, mask tokens such as [NAME_1] included. Chips and the composer both
 * call `onSend`, the page's one send path.
 */
export function CustomerPhone({
  language,
  messages,
  pending,
  options,
  canSend,
  blockedNote,
  onSend,
  empty,
}: {
  language: Language;
  messages: Message[];
  pending: PendingBubble[];
  options: SlotOption[];
  /** False while a turn is in flight, during a server cooldown, or without a conversation. */
  canSend: boolean;
  /** Why sending is off, shown under the composer (English; it is for the demo operator). */
  blockedNote: string | null;
  /** Resolves true when the text was accepted, so the input clears. */
  onSend: (text: string) => Promise<boolean>;
  /** Shown instead of messages when there is no conversation. */
  empty?: string;
}) {
  const copy = CHAT_COPY[language];
  const tag = langTag(language);
  const [draft, setDraft] = useState("");
  const listRef = useRef<HTMLOListElement>(null);

  const count = messages.length + pending.length;
  const scrollKey = `${messages.length}:${pending.map((p) => `${p.localId}${p.status}`).join(",")}`;
  useEffect(() => {
    const el = listRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [scrollKey]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!canSend || !draft.trim()) return;
    const text = draft;
    if (await onSend(text)) setDraft((d) => (d === text ? "" : d));
  };

  return (
    <section className="phone phone--live" lang={tag} aria-label="Customer chat">
      <header className="phone__head">
        <span className="phone__avatar" aria-hidden="true">
          D
        </span>
        <span>
          <span className="phone__title">{copy.title}</span>
          <span className="phone__status">{copy.status}</span>
        </span>
      </header>
      <ol className="phone__msgs" ref={listRef} aria-live="polite" aria-relevant="additions">
        {empty && count === 0 ? (
          <li className="phone__empty" lang="en">
            {empty}
          </li>
        ) : null}
        {messages.map((m) => (
          <li key={m.id} id={`pm-${m.id}`} className={`wa wa--${m.role === "customer" ? "out" : "in"}`}>
            <p lang={langTag(m.language) ?? tag}>{m.text}</p>
            <time dateTime={m.created_at}>{formatTimeIST(m.created_at)}</time>
          </li>
        ))}
        {pending.map((p) => (
          <li key={`p${p.localId}`} className={`wa wa--out wa--pending ${p.status === "failed" ? "is-failed" : ""}`}>
            <p>{p.text}</p>
            <span className="wa__state">{p.status === "failed" ? NOT_SENT[language] : SENDING[language]}</span>
          </li>
        ))}
      </ol>
      {options.length ? (
        <div className="chips chips--scroll" role="group" aria-label={copy.days}>
          {options.map((o) => (
            <button key={`${o.date}-${o.slot}`} type="button" className="chip" disabled={!canSend} onClick={() => void onSend(o.text)}>
              {o.label}
            </button>
          ))}
        </div>
      ) : null}
      <form className="phone__composer" onSubmit={submit}>
        <label htmlFor="wa-text" className="sr-only">
          {copy.placeholder}
        </label>
        <input
          id="wa-text"
          className="phone__input"
          placeholder={copy.placeholder}
          value={draft}
          maxLength={4000}
          onChange={(e) => setDraft(e.target.value)}
          disabled={!canSend && !draft}
          autoComplete="off"
        />
        <button type="submit" className="phone__send" disabled={!canSend || !draft.trim()}>
          {copy.send}
        </button>
      </form>
      {blockedNote ? (
        <p className="phone__note" lang="en" role="status">
          {blockedNote}
        </p>
      ) : null}
    </section>
  );
}
