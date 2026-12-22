import { formatDuration } from "./format";
import type { ConversationState, ConversationSummary, Outcome } from "./types";

// Pilot targets (HANDOFF §1, docs/discovery.md §4).
export const FIRST_CONTACT_TARGET_MS = 30 * 60 * 1000; // first contact within 30 min of the NDR
export const RESOLVE_TARGET_MS = 2 * 60 * 60 * 1000; // first outbound → confirmed write-back < 2 h
/** Warn when 75% of a target is used, so the desk can act before the breach. */
export const WARN_FRACTION = 0.75;

export type SlaTone = "ok" | "warn" | "breach" | "done" | "stopped";

export interface SlaStatus {
  tone: SlaTone;
  /** Short label for the row, e.g. "No contact 42m". */
  label: string;
  /** Sentence for the tooltip / screen readers. */
  description: string;
}

const ACTION_OUTCOMES: ReadonlySet<Outcome> = new Set(["reattempt", "address_update", "prepaid", "rto"]);

/** True only for outcomes that follow an `ok` write (C3.2: an action outcome is set only then). */
export function isRescueOutcome(outcome: Outcome | null): boolean {
  return outcome != null && ACTION_OUTCOMES.has(outcome);
}

function ms(iso: string | null): number | null {
  return iso ? new Date(iso).getTime() : null;
}

/**
 * SLA position of one conversation at `now`.
 * - No first contact yet: measured from the NDR against the 30 min target.
 * - Contacted, not resolved: measured from first contact against the 2 h target.
 * - Resolved: shows the time it took, marked breach if it went over 2 h.
 * - Closed by STOP or abuse: the clock stops.
 */
export function slaStatus(c: ConversationSummary, now: number): SlaStatus {
  const ndr = ms(c.ndr_at) ?? ms(c.created_at) ?? now;
  const first = ms(c.first_contact_at);
  const resolved = ms(c.resolved_at);

  if (c.state === "CLOSED" && !isRescueOutcome(c.outcome)) {
    return { tone: "stopped", label: "Stopped", description: "Closed by opt-out or abuse; no SLA clock." };
  }

  if (first == null) {
    const used = now - ndr;
    const tone = used > FIRST_CONTACT_TARGET_MS ? "breach" : used > FIRST_CONTACT_TARGET_MS * WARN_FRACTION ? "warn" : "ok";
    return {
      tone,
      label: `No contact ${formatDuration(used)}`,
      description: `No first contact ${formatDuration(used)} after the NDR. Target is 30m.`,
    };
  }

  if (resolved != null && isRescueOutcome(c.outcome)) {
    const took = resolved - first;
    return {
      tone: took > RESOLVE_TARGET_MS ? "breach" : "done",
      label: `Resolved in ${formatDuration(took)}`,
      description: `Resolved ${formatDuration(took)} after first contact. Target is 2h.`,
    };
  }

  const used = now - first;
  const tone = used > RESOLVE_TARGET_MS ? "breach" : used > RESOLVE_TARGET_MS * WARN_FRACTION ? "warn" : "ok";
  return {
    tone,
    label: `Open ${formatDuration(used)}`,
    description: `Open ${formatDuration(used)} since first contact. Target is resolved within 2h.`,
  };
}

export function isSlaBreach(c: ConversationSummary, now: number): boolean {
  return slaStatus(c, now).tone === "breach";
}

/** A human must act: the agent handed off, or ops holds the conversation. */
export function needsHuman(c: Pick<ConversationSummary, "state" | "agent_paused">): boolean {
  return c.state === "HANDOFF" || c.agent_paused;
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
