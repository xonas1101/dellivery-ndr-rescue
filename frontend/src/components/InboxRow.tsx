import Link from "next/link";
import { formatINR, langTag, reasonLabel } from "@/lib/format";
import { slaStatus } from "@/lib/sla";
import type { ConversationSummary } from "@/lib/types";
import { LangTag, SlaBadge, StateBadge } from "./Badges";

export function InboxRow({
  c,
  now,
  selected,
  href,
}: {
  c: ConversationSummary;
  now: number;
  selected: boolean;
  href: string;
}) {
  const sla = slaStatus(c, now);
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
          <span className="row__cod">{formatINR(c.cod_amount)}</span>
        </span>
        {c.preview ? (
          <span className="row__preview" lang={langTag(c.preview_language)}>
            {c.preview_role === "ops" ? "Ops: " : c.preview_role === "customer" ? "" : "Agent: "}
            {c.preview}
          </span>
        ) : null}
        <span className="row__line row__tags">
          <StateBadge state={c.state} />
          <LangTag lang={c.language} />
          {c.taken_over_by ? <span className="row__holder">Held by {c.taken_over_by}</span> : null}
        </span>
      </Link>
    </li>
  );
}
