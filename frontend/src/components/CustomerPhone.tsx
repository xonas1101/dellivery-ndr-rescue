"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { CHAT_COPY, PENDING_LABEL } from "@/lib/chatLabels";
import { phoneScroll, type PendingBubble, type WaitNote } from "@/lib/demoChat";
import { formatTimeIST, langTag } from "@/lib/format";
import { hasMasked } from "@/lib/masked";
import type { Language, Message, SlotOption } from "@/lib/types";
import { MaskedText } from "./MaskedText";
import { useChatVoice } from "./useChatVoice";
import { MicButton, VoiceRow } from "./VoiceControls";
import { WaitText } from "./WaitText";

/**
 * What the customer sees, WhatsApp-style, in their script. Message text is the server's
 * masked text, its mask tokens shown as labels. Chips and the composer both call `onSend`, the
 * page's one send path. Mount it with the conversation id as `key`: draft and scroll are per conversation.
 */
export function CustomerPhone({
  language,
  messages,
  pending,
  options,
  canSend,
  note,
  onSend,
  empty,
  voiceOn,
  onVoice,
  fresh = false,
}: {
  language: Language;
  messages: Message[];
  pending: PendingBubble[];
  options: SlotOption[];
  /** False while a turn is in flight, during a server cooldown, or without a conversation. */
  canSend: boolean;
  /** Why sending is off, shown under the composer (English; it is for the demo operator). */
  note: WaitNote | null;
  /** Resolves true when the text should leave the input (see `runTurn`). */
  onSend: (text: string) => Promise<boolean>;
  /** Shown instead of messages when there is no conversation. */
  empty?: string;
  /** Speak new agent replies (F-06). Off until the user turns it on. */
  voiceOn: boolean;
  onVoice: (on: boolean) => void;
  /** Just created on this page: with voice on, the opening message is spoken too. */
  fresh?: boolean;
}) {
  const copy = CHAT_COPY[language];
  const tag = langTag(language);
  const [draft, setDraft] = useState("");
  const listRef = useRef<HTMLOListElement>(null);
  const voice = useChatVoice({ messages, language, voiceOn, fresh, setDraft });

  const count = messages.length + pending.length;
  const prevCount = useRef(0);
  // Chips and notes resize the list, so they re-align it too.
  const scrollKey = `${messages.length}:${pending.map((p) => `${p.localId}${p.status}`).join(",")}:${options.length > 0}:${note != null}`;
  useEffect(() => {
    const el = listRef.current;
    el?.scrollTo({ top: el.scrollHeight, behavior: phoneScroll(prevCount.current, count, document.visibilityState === "hidden") });
    prevCount.current = count;
  }, [scrollKey, count]);

  const sendChip = (text: string) => {
    voice.endListening();
    void onSend(text);
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!canSend || !draft.trim()) return;
    voice.endListening();
    const text = draft;
    if (await onSend(text)) setDraft((d) => (d === text ? "" : d));
  };

  return (
    <>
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
              <p lang={langTag(m.language) ?? tag}>
                <MaskedText text={m.text} />
              </p>
              <time dateTime={m.created_at}>{formatTimeIST(m.created_at)}</time>
            </li>
          ))}
          {pending.map((p) => (
            <li key={`p${p.localId}`} className={`wa wa--out wa--pending ${p.status === "sending" ? "" : "is-failed"}`}>
              <p>{p.text}</p>
              <span className="wa__state">{PENDING_LABEL[p.status][language]}</span>
            </li>
          ))}
        </ol>
        {options.length ? (
          <div className="chips chips--scroll" role="group" aria-label={copy.days}>
            {options.map((o) => (
              <button key={`${o.date}-${o.slot}`} type="button" className="chip" disabled={!canSend} onClick={() => sendChip(o.text)}>
                {o.label}
              </button>
            ))}
          </div>
        ) : null}
        {voice.interim ? (
          <p className="phone__interim">{voice.interim}</p>
        ) : voice.mic === "listening" ? (
          <p className="phone__interim" lang="en">
            Listening…
          </p>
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
          {voice.canListen ? (
            <MicButton language={language} state={voice.mic} speaking={voice.speaking} canSend={canSend} onClick={voice.toggleMic} />
          ) : null}
          <button type="submit" className="phone__send" disabled={!canSend || !draft.trim()}>
            {copy.send}
          </button>
        </form>
        <VoiceRow
          canListen={voice.canListen}
          canSpeak={voice.canSpeak}
          voiceOn={voiceOn}
          speaking={voice.speaking}
          onVoice={onVoice}
          onStop={voice.stopSpeaking}
          notes={voice.notes}
        />
        {note ? (
          <p className="phone__note" lang="en">
            <WaitText note={note} />
          </p>
        ) : null}
      </section>
      {messages.some((m) => hasMasked(m.text)) ? (
        <p className="phone__masknote">Addresses are masked in this view; the customer sees the full text.</p>
      ) : null}
    </>
  );
}
