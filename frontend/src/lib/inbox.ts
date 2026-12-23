import type { Channel, ConversationState, InboxQuery, Language, SortKey } from "./types";

/** What the desk picks in the queue's filter bar; turned into C6.3 query parameters. */
export interface InboxView {
  group: InboxGroup;
  reason: string;
  language: Language | "";
  brand: string;
  channel: Channel | "";
  slaBreach: boolean;
  awb: string;
  sort: SortKey;
  order: "asc" | "desc";
  page: number;
}

export type InboxGroup = "all" | "needs_human" | "taken_over" | "awaiting" | "open" | "resolved" | "closed";

export const GROUPS: { value: InboxGroup; label: string }[] = [
  { value: "all", label: "All" },
  { value: "needs_human", label: "Needs human" },
  { value: "taken_over", label: "Taken over" },
  { value: "awaiting", label: "Awaiting yes" },
  { value: "open", label: "Open" },
  { value: "resolved", label: "Resolved" },
  { value: "closed", label: "Closed" },
];

export const SORTS: { value: SortKey; label: string; order: "asc" | "desc" }[] = [
  { value: "last_activity", label: "Latest activity", order: "desc" },
  { value: "cod_and_rto_cost_at_risk_inr", label: "COD + RTO cost at risk", order: "desc" },
  { value: "sla_due", label: "SLA due soonest", order: "asc" },
  { value: "created_at", label: "Newest conversation", order: "desc" },
];

export const PER_PAGE = 50;

export const DEFAULT_VIEW: InboxView = {
  group: "all",
  reason: "",
  language: "",
  brand: "",
  channel: "",
  slaBreach: false,
  awb: "",
  sort: "last_activity",
  order: "desc",
  page: 1,
};

const OPEN_STATES: ConversationState[] = ["OPENED", "COLLECTING", "AWAITING_CONFIRMATION", "HANDOFF"];

/** C6.3 AWB prefix rule: 1-64 of [A-Za-z0-9_-]. Anything else is not sent. */
export function cleanAwb(s: string): string {
  const t = s.trim();
  return /^[A-Za-z0-9_-]{1,64}$/.test(t) ? t : "";
}

export function toQuery(v: InboxView): InboxQuery {
  const q: InboxQuery = { sort: v.sort, order: v.order, page: v.page, per_page: PER_PAGE };
  switch (v.group) {
    case "needs_human":
      q.needs_human = true;
      break;
    case "taken_over":
      q.taken_over = true;
      break;
    case "awaiting":
      q.state = ["AWAITING_CONFIRMATION"];
      break;
    case "open":
      q.state = OPEN_STATES;
      break;
    case "resolved":
      q.state = ["RESOLVED"];
      break;
    case "closed":
      q.state = ["CLOSED"];
      break;
  }
  if (v.reason) q.reason = [v.reason];
  if (v.language) q.language = [v.language];
  if (v.brand) q.brand = [v.brand];
  if (v.channel) q.channel = [v.channel];
  if (v.slaBreach) q.sla_breach = true;
  const awb = cleanAwb(v.awb);
  if (awb) q.awb = awb;
  return q;
}

/** True when any filter (not sort or page) differs from the default. */
export function isFiltered(v: InboxView): boolean {
  return v.group !== "all" || !!v.reason || !!v.language || !!v.brand || !!v.channel || v.slaBreach || !!cleanAwb(v.awb);
}

/**
 * What the queue's body shows. A failed refresh keeps the loaded rows (`stale`: rows plus a
 * notice), unless they were loaded for other filters or another page than the desk now sees.
 */
export function queueBody(q: { hasPage: boolean; sameView: boolean; loading: boolean; error: string | null }): "error" | "stale" | "loading" | "rows" {
  if (q.error) return q.hasPage && q.sameView ? "stale" : "error";
  return q.loading && !q.hasPage ? "loading" : "rows";
}
