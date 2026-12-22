import { ApiError } from "./api/client";
import { buildSendPayload, type DemoApi } from "./api/demo";
import type { Message } from "./types";

// Pure state for the customer chat and the demo panel (F-04). Components hold these values in
// React state; everything here is testable without a DOM.

/** Union by id, oldest first. Server rows always win over nothing; no row twice. */
export function mergeMessages(current: readonly Message[], incoming: readonly Message[]): Message[] {
  const byId = new Map<number, Message>();
  for (const m of current) byId.set(m.id, m);
  for (const m of incoming) byId.set(m.id, m);
  return [...byId.values()].sort((a, b) => a.id - b.id);
}

/** What the customer's phone shows: customer, agent and desk messages; never system notes. */
export function phoneMessages(messages: readonly Message[]): Message[] {
  return messages.filter((m) => m.role === "customer" || m.role === "agent" || m.role === "ops");
}

/**
 * A text the customer sent that the server has not returned yet. It shows as "sending" and is
 * dropped as soon as the stored (masked) copy arrives through C6.5 or C7, so the bubble that
 * stays is always the server's text.
 */
export interface PendingBubble {
  localId: number;
  text: string;
  /** Highest stored message id when it was sent; a newer stored customer row replaces it. */
  afterId: number;
  status: "sending" | "failed";
}

/** Drops pending bubbles whose stored copy has arrived (a customer row newer than `afterId`). */
export function settlePending(pending: readonly PendingBubble[], messages: readonly Message[]): PendingBubble[] {
  const customerIds = messages.filter((m) => m.role === "customer").map((m) => m.id);
  return pending.filter((p) => p.status === "failed" || !customerIds.some((id) => id > p.afterId));
}

/** A server-imposed wait (`Retry-After` on 429 `demo_rate_limited`, 503 `tms_unavailable`/`conversation_busy`). */
export interface Cooldown {
  until: number;
  code: string;
}

export function cooldownFrom(err: unknown, now: number): Cooldown | null {
  if (!(err instanceof ApiError) || err.retryAfter == null) return null;
  if (err.status !== 429 && err.status !== 503) return null;
  return { until: now + Math.max(1, err.retryAfter) * 1000, code: err.code ?? "" };
}

/** Whole seconds left, 0 when over or none. */
export function secondsLeft(c: Cooldown | null, now: number): number {
  if (!c) return 0;
  return Math.max(0, Math.ceil((c.until - now) / 1000));
}

/** An error text without its fixed "Try again in N s." tail, for when a live countdown is shown instead. */
export function withoutWait(message: string | null): string | null {
  if (message == null) return null;
  return message.replace(/\s*Try again (?:in \d+ s|shortly)\.$/, "");
}

export type TurnResult =
  | { kind: "empty" }
  | { kind: "ok"; messages: Message[] }
  | { kind: "error"; error: ApiError };

const asApiError = (e: unknown) =>
  e instanceof ApiError ? e : new ApiError(e instanceof Error ? e.message : "Unknown error.", null, "client_error");

/**
 * The one customer-send path: chips, typed text and (F-06) voice all call this. Builds the C8.3
 * body with `buildSendPayload` and makes at most one request.
 */
export async function sendCustomerTurn(api: DemoApi, conversationId: string, text: string): Promise<TurnResult> {
  const body = buildSendPayload(text);
  if (!body) return { kind: "empty" };
  try {
    const res = await api.playTurn(conversationId, body);
    return { kind: "ok", messages: res.messages };
  } catch (e) {
    return { kind: "error", error: asApiError(e) };
  }
}

// ---- Non-responder follow-up (C8.6) ---------------------------------------------------------

export type RemindState =
  | { kind: "idle" }
  | { kind: "sending" }
  | { kind: "sent"; at: string }
  | { kind: "already_sent" }
  | { kind: "not_sent"; message: string }
  | { kind: "not_available"; message: string }
  | { kind: "retry"; message: string; cooldown: Cooldown | null }
  | { kind: "error"; message: string };

/** Start state from the C6.4 detail: a reminder the server already recorded means no button. */
export function remindInitial(reminderSentAt: string | null | undefined): RemindState {
  return reminderSentAt ? { kind: "sent", at: reminderSentAt } : { kind: "idle" };
}

/** Maps a C8.6 failure to the panel state. */
export function remindFailure(err: unknown, now: number): RemindState {
  const e = asApiError(err);
  switch (e.code) {
    case "reminder_already_sent":
      return { kind: "already_sent" };
    case "reminder_not_sent":
      return { kind: "not_sent", message: e.message };
    case "not_available":
      return { kind: "not_available", message: e.message };
    case "conversation_busy":
      return { kind: "retry", message: e.message, cooldown: cooldownFrom(e, now) };
    default:
      return { kind: "error", message: e.message };
  }
}

/** The button is off while sending, once a reminder exists, and when the server cannot send one. */
export function remindDisabled(s: RemindState, now: number): boolean {
  switch (s.kind) {
    case "sending":
    case "sent":
    case "already_sent":
    case "not_available":
      return true;
    case "retry":
      return secondsLeft(s.cooldown, now) > 0;
    default:
      return false;
  }
}

export interface RemindRun {
  state: RemindState;
  /** The agent messages the server stored (C8.6), to merge into the chat. Empty on failure. */
  messages: Message[];
}

/** Calls C8.6 exactly once. The text shown is only ever the server's message. */
export async function runRemind(api: DemoApi, conversationId: string, now: () => number): Promise<RemindRun> {
  try {
    const res = await api.remind(conversationId);
    return { state: { kind: "sent", at: res.reminder_sent_at }, messages: res.messages };
  } catch (e) {
    return { state: remindFailure(e, now()), messages: [] };
  }
}

// ---- Chaos (C8.5) ---------------------------------------------------------------------------

export const CHAOS_LEVELS = [
  { rate: 0, label: "Off" },
  { rate: 0.5, label: "Half" },
  { rate: 1, label: "Every write" },
] as const;

/** Label for the rate the server reports (it may be a value the panel does not offer). */
export function chaosLabel(rate: number): string {
  const hit = CHAOS_LEVELS.find((l) => l.rate === rate);
  return hit ? hit.label : `${Math.round(rate * 100)}%`;
}
