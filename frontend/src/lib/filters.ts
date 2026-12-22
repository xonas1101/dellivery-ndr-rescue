import { isSlaBreach, needsHuman } from "./sla";
import type { ConversationSummary, InboxFilters } from "./types";

const OPEN_STATES = new Set(["OPENED", "COLLECTING", "AWAITING_CONFIRMATION", "HANDOFF"]);

/** Client-side filter used by the mock client. F-02 sends the same filters to the C6 list endpoint. */
export function applyFilters(
  list: readonly ConversationSummary[],
  f: InboxFilters,
  now: number,
): ConversationSummary[] {
  return list.filter((c) => {
    if (f.state === "needs_human" && !needsHuman(c)) return false;
    if (f.state === "open" && !OPEN_STATES.has(c.state)) return false;
    if (f.state && f.state !== "needs_human" && f.state !== "open" && c.state !== f.state) return false;
    if (f.reason && c.reason_code !== f.reason) return false;
    if (f.language && c.language !== f.language) return false;
    if (f.brand && c.brand !== f.brand) return false;
    if (f.slaBreach && !isSlaBreach(c, now)) return false;
    return true;
  });
}

/**
 * Queue order for the desk: people-needed first, then SLA breaches, then the most COD value
 * at stake, then oldest NDR. (The ₹-at-risk formula proper is B-13's; until then COD amount
 * on unresolved conversations stands in.)
 */
export function queueOrder(list: readonly ConversationSummary[], now: number): ConversationSummary[] {
  const rank = (c: ConversationSummary) => (needsHuman(c) ? 0 : isSlaBreach(c, now) ? 1 : OPEN_STATES.has(c.state) ? 2 : 3);
  return [...list].sort((a, b) => {
    const r = rank(a) - rank(b);
    if (r !== 0) return r;
    const atRisk = (c: ConversationSummary) => (OPEN_STATES.has(c.state) ? c.cod_amount ?? 0 : 0);
    const v = atRisk(b) - atRisk(a);
    if (v !== 0) return v;
    return new Date(a.ndr_at).getTime() - new Date(b.ndr_at).getTime();
  });
}

export interface QueueCounts {
  open: number;
  needsHuman: number;
  breaching: number;
  awaitingYes: number;
}

export function queueCounts(list: readonly ConversationSummary[], now: number): QueueCounts {
  let open = 0;
  let human = 0;
  let breaching = 0;
  let awaiting = 0;
  for (const c of list) {
    if (OPEN_STATES.has(c.state)) open += 1;
    if (needsHuman(c)) human += 1;
    if (OPEN_STATES.has(c.state) && isSlaBreach(c, now)) breaching += 1;
    if (c.state === "AWAITING_CONFIRMATION") awaiting += 1;
  }
  return { open, needsHuman: human, breaching, awaitingYes: awaiting };
}
