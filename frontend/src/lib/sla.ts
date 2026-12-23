import { formatDuration } from "./format";
import type { ConversationState, InboxItem, Outcome } from "./types";

// Pilot targets (HANDOFF §1, docs/discovery.md §4; the server applies them in C6.3.1).
export const FIRST_CONTACT_TARGET_MS = 30 * 60 * 1000;
export const RESOLVE_TARGET_MS = 2 * 60 * 60 * 1000;
/** Warn when less than this share of the target is left, so the desk acts before the breach. */
export const WARN_LEFT_FRACTION = 0.25;

export type SlaTone = "ok" | "warn" | "breach" | "done" | "stopped";

export interface SlaStatus {
  tone: SlaTone;
  /** Short label for the row, e.g. "Contact due 12m". */
  label: string;
  /** Sentence for the tooltip and screen readers. */
  description: string;
}

const ACTION_OUTCOMES: ReadonlySet<string> = new Set(["reattempt", "address_update", "prepaid", "rto"]);

/** True only for outcomes that follow an `ok` write (C3.2: an action outcome is set only then). */
export function isRescueOutcome(outcome: Outcome | null): boolean {
  return outcome != null && ACTION_OUTCOMES.has(outcome);
}

/**
 * Row badge from the server's C6.3 `sla` object. The server decides met / breached / pending;
 * the client only turns the due time into a countdown at `now`.
 */
export function slaStatus(c: Pick<InboxItem, "sla" | "state">, now: number): SlaStatus {
  const s = c.sla;
  if (s.first_contact === "breached") {
    return { tone: "breach", label: "Contact late", description: "First contact came after the 30 minute target, or has not happened and the target has passed." };
  }
  if (s.resolve === "breached") {
    return { tone: "breach", label: "Resolve late", description: "Not resolved within 2 hours of first contact." };
  }
  if (s.first_contact === "pending" && s.first_contact_due_at) {
    const left = Date.parse(s.first_contact_due_at) - now;
    return {
      tone: left < FIRST_CONTACT_TARGET_MS * WARN_LEFT_FRACTION ? "warn" : "ok",
      label: `Contact due ${formatDuration(left)}`,
      description: `No first contact yet. ${formatDuration(left)} left of the 30 minute target.`,
    };
  }
  if (s.resolve === "pending" && s.resolve_due_at) {
    const left = Date.parse(s.resolve_due_at) - now;
    return {
      tone: left < RESOLVE_TARGET_MS * WARN_LEFT_FRACTION ? "warn" : "ok",
      label: `Resolve due ${formatDuration(left)}`,
      description: `Open. ${formatDuration(left)} left of the 2 hour resolve target.`,
    };
  }
  if (s.resolve === "met") {
    return { tone: "done", label: "Resolved in time", description: "Resolved within 2 hours of first contact." };
  }
  if (c.state === "CLOSED") {
    return { tone: "stopped", label: "No SLA", description: "Closed by opt-out or abuse; no resolve clock." };
  }
  return { tone: "stopped", label: "No SLA", description: "No SLA clock applies yet." };
}

export const STATE_LABEL: Record<ConversationState, string> = {
  OPENED: "Greeting sent",
  COLLECTING: "Collecting",
  AWAITING_CONFIRMATION: "Awaiting yes",
  RESOLVED: "Resolved",
  HANDOFF: "Needs human",
  CLOSED: "Closed",
};

export const STATE_DESCRIPTION: Record<ConversationState, string> = {
  OPENED: "Greeting sent, no customer reply yet.",
  COLLECTING: "The agent is collecting a slot, address or payment choice.",
  AWAITING_CONFIRMATION: "Confirm-back sent; waiting for the customer's yes.",
  RESOLVED: "A write-back succeeded or was verified.",
  HANDOFF: "Handed to the desk. The agent makes no writes.",
  CLOSED: "Terminal: opted out (STOP) or closed for abuse.",
};

export const OUTCOME_LABEL: Record<Outcome, string> = {
  reattempt: "Re-attempt booked",
  address_update: "Address updated",
  prepaid: "Switched to prepaid",
  rto: "Return confirmed",
  opt_out: "Opted out",
  closed: "Closed (abuse)",
  handoff: "Handed off",
  no_reply: "No reply",
};

/** C6.3 `writeback` on a row: an unresolved write always shows; only succeeded/verified with none open read as done. */
export function writebackLabel(w: InboxItem["writeback"]): { tone: "done" | "pending" | "blocked" | null; text: string } | null {
  if (!w.latest_status) return null;
  if (w.unresolved_ops > 0) return { tone: "pending", text: w.unresolved_ops > 1 ? `${w.unresolved_ops} writes not confirmed` : "Not confirmed" };
  if (w.latest_status === "succeeded" || w.latest_status === "verified") return { tone: "done", text: "Written" };
  if (w.latest_status === "rejected") return { tone: "blocked", text: "Rejected" };
  return { tone: "pending", text: "Not confirmed" };
}
