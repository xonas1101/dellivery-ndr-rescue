import { ApiError } from "./api/client";
import { buildSendPayload, type DemoApi } from "./api/demo";
import { reconcileBundle } from "./desk";
import type { Bundle } from "./liveApply";
import type { ConversationDetail, Message } from "./types";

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
  /** `failed`: the server refused it. `unconfirmed`: it may or may not be stored. */
  status: "sending" | "failed" | "unconfirmed";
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

/**
 * True when the customer row may be stored although the turn failed: no answer, an answer we
 * cannot read, or a 5xx. A busy conversation (503) was refused before anything was stored.
 */
export function isUncertain(e: ApiError): boolean {
  if (e.code === "conversation_busy") return false;
  return e.status == null || e.status >= 500 || e.code === "bad_response";
}

const UNCERTAIN_TAIL = "The message may or may not have been stored. The chat is reloaded from the server; check it before sending again.";

/** Sends and follow-up of the one open conversation. Results for any other are ignored. */
export interface ChatFlow {
  conversationId: string | null;
  pending: PendingBubble[];
  /** `localId` of the turn in flight, or null. */
  busyId: number | null;
  error: string | null;
  cooldown: Cooldown | null;
  remind: RemindState;
}

export const INITIAL_FLOW: ChatFlow = { conversationId: null, pending: [], busyId: null, error: null, cooldown: null, remind: { kind: "idle" } };

export type ChatFlowEvent =
  | { type: "open"; conversationId: string | null }
  | { type: "start"; conversationId: string; localId: number; text: string; afterId: number }
  /** The server took the turn; its bubble stays until the stored copy is in. */
  | { type: "ok"; conversationId: string; localId: number }
  /** There was nothing to send. */
  | { type: "cancel"; conversationId: string; localId: number }
  | { type: "fail"; conversationId: string; localId: number; error: ApiError; now: number }
  /** The stored messages changed. */
  | { type: "messages"; conversationId: string; messages: readonly Message[] }
  | { type: "remind"; conversationId: string; state: RemindState };

export function chatFlow(s: ChatFlow, e: ChatFlowEvent): ChatFlow {
  if (e.type === "open") return { ...INITIAL_FLOW, conversationId: e.conversationId };
  if (e.conversationId !== s.conversationId) return s;
  switch (e.type) {
    case "start":
      if (s.busyId != null) return s;
      return {
        ...s,
        pending: [...s.pending.filter((p) => p.status === "sending"), { localId: e.localId, text: e.text, afterId: e.afterId, status: "sending" }],
        busyId: e.localId,
        error: null,
        cooldown: null,
      };
    case "ok":
      return s.busyId === e.localId ? { ...s, busyId: null } : s;
    case "cancel":
      return s.busyId === e.localId ? { ...s, busyId: null, pending: s.pending.filter((p) => p.localId !== e.localId) } : s;
    case "fail": {
      if (s.busyId !== e.localId) return s;
      const uncertain = isUncertain(e.error);
      // No bubble left means its stored copy arrived before the error did.
      const unknown = uncertain && s.pending.some((p) => p.localId === e.localId);
      return {
        ...s,
        busyId: null,
        pending: s.pending.map((p) => (p.localId === e.localId ? { ...p, status: uncertain ? "unconfirmed" : "failed" } : p)),
        error: unknown ? `${withoutWait(e.error.message)} ${UNCERTAIN_TAIL}` : e.error.message,
        cooldown: cooldownFrom(e.error, e.now),
      };
    }
    case "messages": {
      const pending = settlePending(s.pending, e.messages);
      if (pending.length === s.pending.length) return s;
      const settledUnknown = s.pending.some((p) => p.status === "unconfirmed") && !pending.some((p) => p.status === "unconfirmed");
      return { ...s, pending, error: settledUnknown ? null : s.error };
    }
    case "remind":
      return { ...s, remind: e.state };
  }
}

/**
 * One customer turn. Resolves true when the text should leave the composer: the server took it,
 * or may have (the bubble keeps the text, so a second Enter cannot send it twice). The refresh is
 * not awaited: the draft has to clear in the same step that enables Send again.
 */
export async function runTurn(o: {
  api: DemoApi;
  conversationId: string;
  text: string;
  localId: number;
  afterId: number;
  now: () => number;
  dispatch: (e: ChatFlowEvent) => void;
  onMessages: (messages: Message[]) => void;
  refresh: () => Promise<unknown>;
}): Promise<boolean> {
  const { conversationId, localId } = o;
  o.dispatch({ type: "start", conversationId, localId, text: o.text, afterId: o.afterId });
  const res = await sendCustomerTurn(o.api, conversationId, o.text);
  if (res.kind === "empty") {
    o.dispatch({ type: "cancel", conversationId, localId });
    return false;
  }
  if (res.kind === "error") {
    o.dispatch({ type: "fail", conversationId, localId, error: res.error, now: o.now() });
    if (!isUncertain(res.error)) return false;
  } else {
    o.onMessages(res.messages);
    o.dispatch({ type: "ok", conversationId, localId });
  }
  void o.refresh().catch(() => undefined);
  return true;
}

/**
 * Applies a full re-read of the conversation. Rows are a union, so an answer that lands late
 * never removes newer ones; `outdated` (a later read already landed) also keeps the shown detail.
 */
export function mergeRefresh(cur: Bundle | null, fresh: Bundle, outdated: boolean): Bundle {
  if (!cur || cur.detail.id !== fresh.detail.id) return fresh;
  return reconcileBundle(cur, outdated ? { ...fresh, detail: cur.detail } : fresh);
}

// ---- Notes shown while the server makes us wait -----------------------------------------------

/** `text` is announced to screen readers; `tick` is the countdown, kept out of the live region. */
export interface WaitNote {
  text: string;
  tick: string | null;
}

type InControl = Pick<ConversationDetail, "state" | "agent_paused" | "taken_over_by">;

/** Why sending is off (or just opened again), under the composer. */
export function phoneNote(d: InControl, error: string | null, cooldown: Cooldown | null, now: number): WaitNote | null {
  const s = secondsLeft(cooldown, now);
  if (s > 0) return { text: `${withoutWait(error) ?? "The server asked us to wait."} Sending is paused.`, tick: `Sending opens in ${s} s.` };
  if (error && !cooldown) return { text: error, tick: null };
  if (d.agent_paused)
    return { text: `${d.taken_over_by ?? "The desk"} holds this conversation. The agent will not reply; desk messages arrive here.`, tick: null };
  if (d.state === "CLOSED") return { text: "This conversation is closed.", tick: null };
  return cooldown ? { text: "The wait is over. You can send again.", tick: null } : null;
}

/** The error under "Create sandbox NDR". The button carries the countdown. */
export function createNote(error: string | null, cooldown: Cooldown | null, now: number): { text: string; over: boolean } | null {
  if (!error) return null;
  if (!cooldown) return { text: error, over: false };
  return secondsLeft(cooldown, now) > 0
    ? { text: withoutWait(error)!, over: false }
    : { text: "The wait is over. You can create a new NDR.", over: true };
}

export function remindNote(message: string, cooldown: Cooldown | null, now: number): WaitNote {
  if (!cooldown) return { text: message, tick: null };
  const s = secondsLeft(cooldown, now);
  return s > 0
    ? { text: withoutWait(message)!, tick: `Try again in ${s} s.` }
    : { text: "The wait is over. You can send the follow-up again.", tick: null };
}

/** The pacing line of the demo panel. */
export function paceNote(create: Cooldown | null, turn: Cooldown | null, intervalS: number | null, now: number): WaitNote {
  const c = secondsLeft(create, now);
  const t = secondsLeft(turn, now);
  const text: string[] = [];
  const tick: string[] = [];
  if (c > 0) {
    text.push(
      create?.code === "min_interval" && intervalS != null
        ? `New NDRs are paced: one every ${intervalS} s.`
        : "The server asked us to wait before the next new NDR (Retry-After).",
    );
    tick.push(`New NDR in ${c} s.`);
  }
  if (t > 0) {
    text.push("The server asked us to wait before the next customer turn (Retry-After).");
    tick.push(`Customer turn in ${t} s.`);
  }
  return text.length ? { text: text.join(" "), tick: tick.join(" ") } : { text: "No wait requested by the server.", tick: null };
}

/**
 * How the phone moves to its end: a new message may scroll smoothly (the CSS decides, so reduced
 * motion is respected). The first load, layout changes and hidden tabs, where smooth scrolling
 * does not run, jump.
 */
export function phoneScroll(prevCount: number, count: number, hidden: boolean): "auto" | "instant" {
  return prevCount > 0 && count > prevCount && !hidden ? "auto" : "instant";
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
