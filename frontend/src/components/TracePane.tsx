"use client";

import Link from "next/link";
import { useEffect, useMemo, useRef } from "react";
import { formatDateTimeIST, formatINR, formatTimeIST, reasonLabel } from "@/lib/format";
import { OUTCOME_LABEL, STATE_LABEL, isRescueOutcome } from "@/lib/sla";
import { buildTrace } from "@/lib/trace";
import { Button } from "./Button";
import { Icon } from "./Icon";
import { MaskedText } from "./MaskedText";
import type { ConversationBundle } from "./ThreadPane";
import { TraceItem, WriteChainItem } from "./TraceItem";

export function TracePane({
  bundle,
  open,
  onClose,
  onShowMessage,
  hrefFor,
}: {
  bundle: ConversationBundle | null;
  open: boolean;
  onClose: () => void;
  onShowMessage: (id: number) => void;
  hrefFor: (id: string) => string;
}) {
  const titleRef = useRef<HTMLHeadingElement>(null);
  // Drawer mode: move focus into the drawer when it opens, so keyboard users land in it.
  useEffect(() => {
    if (open) titleRef.current?.focus({ preventScroll: true });
  }, [open]);

  return (
    <aside id="trace" className={`pane pane--trace ${open ? "is-open" : ""}`} aria-labelledby="trace-title">
      <header className="pane__head">
        <h2 id="trace-title" className="pane__title" tabIndex={-1} ref={titleRef}>
          Shipment and decision trace
        </h2>
        <Button variant="quiet" size="sm" className="trace__close" onClick={onClose} aria-label="Close decision trace">
          <Icon name="close" />
        </Button>
      </header>
      {bundle ? <TraceBody bundle={bundle} onShowMessage={onShowMessage} hrefFor={hrefFor} /> : <p className="pane__placeholder">No conversation selected.</p>}
    </aside>
  );
}

export function TraceBody({ bundle, onShowMessage, hrefFor }: { bundle: ConversationBundle; onShowMessage: (id: number) => void; hrefFor: (id: string) => string }) {
  const { detail: d, timeline } = bundle;
  const sh = d.shipment;
  const rescued = isRescueOutcome(d.outcome);
  const entries = useMemo(() => buildTrace(timeline, d.ops), [timeline, d.ops]);
  return (
    <div className="pane__body trace">
      <dl className="facts">
        <div>
          <dt>Outcome</dt>
          <dd className={rescued ? "facts__outcome is-done" : "facts__outcome"}>{d.outcome ? OUTCOME_LABEL[d.outcome] : "None yet"}</dd>
        </div>
        <div>
          <dt>At risk</dt>
          <dd title="COD + RTO cost at risk: an upper bound on what this shipment costs if it goes back. Not a forecast.">
            {d.cod_and_rto_cost_at_risk_inr > 0 ? formatINR(d.cod_and_rto_cost_at_risk_inr) : "Nothing"}
          </dd>
        </div>
        <div>
          <dt>TMS status</dt>
          <dd className="ident">{sh.tms_status ?? "–"}</dd>
        </div>
        <div>
          <dt>Payment</dt>
          <dd>
            {sh.payment_mode} {sh.cod_amount ? formatINR(sh.cod_amount) : ""}
          </dd>
        </div>
        <div>
          <dt>NDR</dt>
          <dd>
            {reasonLabel(sh.reason_code)}, attempt {sh.attempt_no}
            {sh.attempted_at ? <span className="facts__sub">{formatDateTimeIST(sh.attempted_at)}</span> : null}
          </dd>
        </div>
        <div>
          <dt>Customer</dt>
          <dd>
            {sh.customer.initials ?? "–"} <span className="ident">{sh.customer.phone ?? ""}</span>
          </dd>
        </div>
        <div className="facts__wide">
          <dt>Deliver to</dt>
          <dd>
            {sh.address.line1 ? (
              <>
                <MaskedText text={sh.address.line1} />,{" "}
              </>
            ) : null}
            {sh.address.city ?? "–"} <span className="ident">{sh.address.pincode ?? ""}</span>
          </dd>
        </div>
        {sh.items.length ? (
          <div className="facts__wide">
            <dt>Items</dt>
            <dd>{sh.items.map((i) => `${i.qty} × ${i.name}`).join(", ")}</dd>
          </div>
        ) : null}
        {d.channel === "eval" ? (
          <div className="facts__wide">
            <dt>Source</dt>
            <dd>Organiser test, tenant <span className="ident">{d.tenant}</span></dd>
          </div>
        ) : null}
      </dl>

      {d.ops.length ? (
        <>
          <h3 className="trace__title">Write-backs</h3>
          <ul className="oplist">
            {d.ops.map((op) => {
              const done = op.status === "succeeded" || op.status === "verified";
              return (
                <li key={op.id} className={`oplist__row ${done ? "is-done" : ""}`}>
                  <span className="oplist__id">#{op.id}</span>
                  <span className="oplist__action">{op.action.replace(/_/g, " ")}</span>
                  <span className={`wbtag wbtag--${done ? "done" : op.status === "rejected" ? "blocked" : "pending"}`}>
                    {done ? (op.status === "verified" ? "Verified" : "Written") : op.status === "rejected" ? "Rejected" : op.not_sent ? "Not sent" : "Not confirmed"}
                  </span>
                  <span className="oplist__meta">
                    {op.attempts} {op.attempts === 1 ? "attempt" : "attempts"}
                    {op.next_retry_at && !done ? `, retry ${formatTimeIST(op.next_retry_at)}` : ""}
                  </span>
                </li>
              );
            })}
          </ul>
        </>
      ) : null}

      {d.other_conversations.length ? (
        <>
          <h3 className="trace__title">Other conversations on this shipment</h3>
          <ul className="others">
            {d.other_conversations.map((o) => (
              <li key={o.id}>
                <Link href={hrefFor(o.id)} scroll={false} className="linkish">
                  Started {formatDateTimeIST(o.created_at)}
                </Link>{" "}
                <span className="others__state">{STATE_LABEL[o.state] ?? o.state}</span>
              </li>
            ))}
          </ul>
        </>
      ) : null}

      <h3 className="trace__title">Decision trace</h3>
      {entries.length ? (
        <ol className="rail" aria-label="Decision trace, oldest first">
          {entries.map((x) =>
            x.kind === "chain" ? (
              <WriteChainItem key={`c${x.chain.key}`} chain={x.chain} />
            ) : (
              <TraceItem key={`e${x.event.id}`} event={x.event} onShowMessage={onShowMessage} />
            ),
          )}
        </ol>
      ) : (
        <p className="pane__placeholder">No events recorded yet.</p>
      )}
    </div>
  );
}
