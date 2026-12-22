import Link from "next/link";
import { formatINR, langTag, reasonLabel } from "@/lib/format";
import { slaStatus, writebackLabel } from "@/lib/sla";
import type { InboxItem } from "@/lib/types";
import { LangTag, SlaBadge, StateBadge } from "./Badges";
import { MaskedText } from "./MaskedText";

export function InboxRow({ c, now, selected, href }: { c: InboxItem; now: number; selected: boolean; href: string }) {
  const sla = slaStatus(c, now);
  const wb = writebackLabel(c.writeback);
  const atRisk = c.cod_and_rto_cost_at_risk_inr;
  return (
    <li className={`row ${selected ? "is-selected" : ""} ${c.agent_paused ? "is-held" : ""}`}>
      <Link href={href} scroll={false} className="row__link" aria-current={selected ? "true" : undefined} data-row-id={c.id}>
        <span className="row__line">
          <span className="row__awb ident">{c.awb}</span>
          <SlaBadge sla={sla} />
        </span>
        <span className="row__line row__meta">
          <span className="row__brand">{c.brand}</span>
          <span className="row__reason">{reasonLabel(c.reason_code)}</span>
          <span className="row__cod" title="COD + RTO cost at risk: COD not collected plus reverse logistics if this shipment goes back. An upper bound, not a forecast.">
            {atRisk > 0 ? (
              <>
                <span className="sr-only">COD + RTO cost at risk </span>
                {formatINR(atRisk)}
              </>
            ) : (
              <span className="row__cod--none">
                <span className="sr-only">Nothing at risk, </span>
                {c.cod_amount ? `COD ${formatINR(c.cod_amount)}` : "Prepaid"}
              </span>
            )}
          </span>
        </span>
        {c.last_message ? (
          <span className="row__preview" lang={c.last_message.role === "customer" || c.last_message.role === "agent" ? langTag(c.language) : undefined}>
            {c.last_message.role === "ops" ? "Ops: " : c.last_message.role === "agent" ? "Agent: " : c.last_message.role === "system" ? "Note: " : ""}
            <MaskedText text={c.last_message.text} />
          </span>
        ) : null}
        <span className="row__line row__tags">
          <StateBadge state={c.state} />
          <LangTag lang={c.language} />
          {wb ? <span className={`wbtag wbtag--${wb.tone}`}>{wb.text}</span> : null}
          {c.channel === "eval" ? <span className="row__chip">Organiser test</span> : null}
          {c.opted_out ? <span className="row__chip">Opted out</span> : null}
          {c.taken_over_by ? <span className="row__holder">Held by {c.taken_over_by}</span> : null}
        </span>
      </Link>
    </li>
  );
}
