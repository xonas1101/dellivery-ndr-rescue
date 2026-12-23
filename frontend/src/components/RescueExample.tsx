"use client";

import { useEffect, useRef, useState } from "react";
import { CHAT_COPY } from "@/lib/chatLabels";
import { formatSlotDate, langTag } from "@/lib/format";
import { NATIVE_NAME, exampleThread, nextDeliveryDate, type Answer } from "@/lib/homeExample";
import type { Language } from "@/lib/types";

const LANGUAGES = Object.keys(NATIVE_NAME) as Language[];

const SLIP: Record<"yes" | "no" | "open", { tone: "failed" | "booked"; status: string; next: string | null; written: string }> = {
  open: { tone: "failed", status: "Delivery failed", next: "None booked", written: "Nothing yet. The agent is waiting for a yes." },
  no: { tone: "failed", status: "Delivery failed", next: "None booked", written: "Nothing. The customer said no, so the agent asks again." },
  yes: { tone: "booked", status: "Re-attempt booked", next: null, written: "One booking, made after the yes." },
};

/**
 * The home page's worked example: the visitor answers the confirm-back as the customer and sees
 * what the TMS holds before and after. Runs in the page only; no request is made.
 */
export function RescueExample() {
  const [language, setLanguage] = useState<Language>("hi");
  const [answer, setAnswer] = useState<Answer>(null);
  const [touched, setTouched] = useState(false);
  // The page is built once and served for days, so the date is set in the browser.
  const [date, setDate] = useState("2026-12-24");
  useEffect(() => setDate(nextDeliveryDate(new Date())), []);

  const listRef = useRef<HTMLOListElement>(null);
  useEffect(() => {
    const el = listRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [language, answer]);

  const { lines, yes, no } = exampleThread(language, date, answer);
  const slip = SLIP[answer ?? "open"];
  const tag = langTag(language);
  const reply = (a: Answer) => {
    setTouched(true);
    setAnswer(a);
  };

  return (
    <section className="rescue" aria-labelledby="rescue-title">
      <div className="rescue__bar">
        <h2 id="rescue-title" className="rescue__title">
          Try it: answer as the customer
        </h2>
        <fieldset className="segmented rescue__langs">
          <legend className="sr-only">Customer language</legend>
          {LANGUAGES.map((l) => (
            <label key={l} className={`segmented__item ${l === language ? "is-on" : ""}`} lang={langTag(l)}>
              <input
                type="radio"
                name="rescue-language"
                className="sr-only"
                checked={l === language}
                onChange={() => {
                  setLanguage(l);
                  setAnswer(null);
                  setTouched(false); // keep the focus on the language radios
                }}
              />
              {NATIVE_NAME[l]}
            </label>
          ))}
        </fieldset>
      </div>

      <div className="rescue__stage">
        <div className="phone rescue__phone">
          <div className="phone__head">
            <span className="phone__avatar" aria-hidden="true">
              D
            </span>
            <span>
              <span className="phone__title">Dellivery</span>
              <span className="phone__status" lang={tag}>
                {CHAT_COPY[language].status}
              </span>
            </span>
          </div>
          <ol ref={listRef} className="phone__msgs" aria-live="polite" aria-label="Example conversation">
            {lines.map((m, i) => (
              <li key={`${language}-${i}`} className={`wa ${m.from === "agent" ? "wa--in" : "wa--out"} ${i > 2 ? "rescue__new" : ""}`}>
                <span className="sr-only">{m.from === "agent" ? "Agent: " : "Customer: "}</span>
                <p lang={tag}>{m.text}</p>
              </li>
            ))}
          </ol>
          <div className="rescue__reply">
            {answer === null ? (
              <>
                <button key="yes" type="button" className="rescue__yes" lang={tag} autoFocus={touched} onClick={() => reply("yes")}>
                  {yes}
                </button>
                <button key="no" type="button" className="rescue__no" lang={tag} onClick={() => reply("no")}>
                  {no}
                </button>
              </>
            ) : (
              <button key="again" type="button" className="rescue__no" autoFocus onClick={() => reply(null)}>
                Start over
              </button>
            )}
          </div>
        </div>

        <div className={`waybill waybill--${slip.tone}`}>
          <p className="waybill__status" role="status">
            <span className="waybill__node" aria-hidden="true" />
            {slip.status}
          </p>
          <dl className="waybill__rows">
            <div>
              <dt>Order</dt>
              <dd>Wakefit, ₹1,499 cash on delivery</dd>
            </div>
            <div>
              <dt>Why it failed</dt>
              <dd>Customer not reachable, attempt 2</dd>
            </div>
            <div>
              <dt>Next attempt</dt>
              <dd className="waybill__next">{slip.next ?? formatSlotDate(date, "morning")}</dd>
            </div>
            <div>
              <dt>Written to the TMS</dt>
              <dd>{slip.written}</dd>
            </div>
          </dl>
          <p className="waybill__foot">Example shipment. Nothing leaves this page.</p>
        </div>
      </div>
    </section>
  );
}
