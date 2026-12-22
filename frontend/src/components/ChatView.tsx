"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { CHAT_COPY, SLOT_LABELS, formatChipDate } from "@/lib/chatLabels";
import { LANGUAGE_LABEL, formatTimeIST, langTag } from "@/lib/format";
import { MOCK_CONVERSATIONS } from "@/lib/mock/data";
import { LANGUAGES, type Language } from "@/lib/types";

// Preview only (F-01). F-04 connects this to the demo endpoints (C8) and makes chips send.
const SAMPLE_BY_LANG: Record<Language, string> = {
  en: "1b6d9e05-7f2a-4c83-b1d4-6e0a9c5f2b05",
  hi: "d1f7a3c9-8e25-4b04-9c6a-0e3b5d7f2a11",
  hinglish: "c9d04f33-2e81-4a6b-b7c0-1f5e8a2d4c03",
  ta: "a2b7e410-91c5-4f0d-8e2a-5d6c3b8f7e02",
};
const DAYS = ["2026-12-23", "2026-12-24", "2026-12-25"];

export function ChatView() {
  const params = useSearchParams();
  const raw = params.get("l");
  const lang: Language = (LANGUAGES as readonly string[]).includes(raw ?? "") ? (raw as Language) : "hi";
  const conv = MOCK_CONVERSATIONS.find((c) => c.summary.id === SAMPLE_BY_LANG[lang])!;
  const copy = CHAT_COPY[lang];
  const tag = langTag(lang);

  return (
    <div className="chatpage">
      <nav className="chatpage__langs" aria-label="Preview language">
        {LANGUAGES.map((l) => (
          <Link key={l} href={`/chat/?l=${l}`} aria-current={l === lang ? "page" : undefined} className="chatpage__lang">
            {LANGUAGE_LABEL[l]}
          </Link>
        ))}
      </nav>
      <section className="phone" lang={tag} aria-label="Customer chat preview">
        <header className="phone__head">
          <span className="phone__avatar" aria-hidden="true">
            D
          </span>
          <span>
            <span className="phone__title">{copy.title}</span>
            <span className="phone__status">{copy.status}</span>
          </span>
        </header>
        <ol className="phone__msgs">
          {conv.messages
            .filter((m) => m.role !== "system")
            .map((m) => (
              <li key={m.id} className={`wa wa--${m.role === "customer" ? "out" : "in"}`}>
                <p lang={langTag(m.language)}>{m.text}</p>
                <time dateTime={m.created_at}>{formatTimeIST(m.created_at)}</time>
              </li>
            ))}
        </ol>
        <div className="chips" role="group" aria-label={copy.days}>
          {DAYS.map((d) => (
            <button key={d} type="button" className="chip" disabled>
              {formatChipDate(d, lang)}
            </button>
          ))}
        </div>
        <div className="chips" role="group" aria-label={copy.times}>
          {(["morning", "afternoon", "evening"] as const).map((s) => (
            <button key={s} type="button" className="chip" disabled>
              {SLOT_LABELS[lang][s]}
            </button>
          ))}
        </div>
        <form className="phone__composer" onSubmit={(e) => e.preventDefault()}>
          <label htmlFor="wa-text" className="sr-only">
            {copy.placeholder}
          </label>
          <input id="wa-text" className="phone__input" placeholder={copy.placeholder} disabled />
          <button type="submit" className="phone__send" disabled>
            {copy.send}
          </button>
        </form>
      </section>
      <p className="chatpage__note">Preview with sample messages. Chips and sending connect in F-04.</p>
    </div>
  );
}
