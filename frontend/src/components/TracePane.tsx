"use client";

import { useEffect, useRef } from "react";
import { formatINR, formatSlotDate, reasonLabel } from "@/lib/format";
import { OUTCOME_LABEL, isRescueOutcome } from "@/lib/sla";
import type { ConversationDetail } from "@/lib/types";
import { Button } from "./Button";
import { Icon } from "./Icon";
import { TraceItem } from "./TraceItem";

export function TracePane({
  detail,
  open,
  onClose,
  onShowMessage,
}: {
  detail: ConversationDetail | null;
  open: boolean;
  onClose: () => void;
  onShowMessage: (id: number) => void;
}) {
  const titleRef = useRef<HTMLHeadingElement>(null);
  // Drawer mode: move focus into the drawer when it opens, so keyboard users land in it.
  useEffect(() => {
    if (open) titleRef.current?.focus();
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
      {detail ? <TraceBody detail={detail} onShowMessage={onShowMessage} /> : <p className="pane__placeholder">No conversation selected.</p>}
    </aside>
  );
}

function TraceBody({ detail, onShowMessage }: { detail: ConversationDetail; onShowMessage: (id: number) => void }) {
  const { shipment: sh, summary: s, events } = detail;
  const rescued = isRescueOutcome(s.outcome);
  return (
    <div className="pane__body trace">
      <dl className="facts">
        <div>
          <dt>Outcome</dt>
          <dd className={rescued ? "facts__outcome is-done" : "facts__outcome"}>{s.outcome ? OUTCOME_LABEL[s.outcome] : "None yet"}</dd>
        </div>
        <div>
          <dt>TMS status</dt>
          <dd className="ident">{sh.tms_status ?? "–"}</dd>
        </div>
        <div>
          <dt>Next attempt</dt>
          <dd>{sh.next_attempt ? formatSlotDate(sh.next_attempt.date, sh.next_attempt.slot) : "–"}</dd>
        </div>
        <div>
          <dt>Payment</dt>
          <dd>
            {sh.payment_mode} {sh.cod_amount != null ? formatINR(sh.cod_amount) : ""}
          </dd>
        </div>
        <div>
          <dt>NDR</dt>
          <dd>
            {reasonLabel(sh.reason_code)}, attempt {sh.attempt_no}
          </dd>
        </div>
        <div>
          <dt>Deliver to</dt>
          <dd>
            {sh.city ?? "–"} {sh.pincode_masked ?? ""}
          </dd>
        </div>
      </dl>

      <h3 className="trace__title">Decision trace</h3>
      <ol className="rail" aria-label="Decision trace, oldest first">
        {events.map((e) => (
          <TraceItem key={e.id} event={e} onShowMessage={onShowMessage} />
        ))}
      </ol>
    </div>
  );
}
