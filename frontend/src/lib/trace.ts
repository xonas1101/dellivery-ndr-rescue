import { formatSlotDate, reasonLabel } from "./format";
import type { Message, OpView, TimelineCategory, TimelineItem } from "./types";

/**
 * Visual tone of a decision-trace step.
 * - `done`: only `writeback_succeeded` and `writeback_verified`. Nothing else may look done
 *   (hard rule: never display an action as done unless the backend reports succeeded/verified).
 * - `pending`: outcome unknown (`writeback_requested`, `writeback_unconfirmed`).
 * - `blocked`: deliberately not written (guard, rejection, cancellation, not sent).
 * - `failed`: tried and not confirmed; may have landed.
 * - `human`: a person must act or did act.
 * - `info`: everything else.
 */
export type TraceTone = "done" | "pending" | "blocked" | "failed" | "human" | "info";

export interface TraceField {
  label: string;
  value: string;
  /** Rendered in the identifier style (AWB, idempotency key). */
  code?: boolean;
  /** Full value for title/copy when `value` is shortened. */
  full?: string;
}

export interface TraceStep {
  title: string;
  tone: TraceTone;
  fields: TraceField[];
  /** The message this step refers to (confirm_back, intent, reminder). */
  messageId: number | null;
  /** Overrides the tone's default status word (e.g. "Refused" for a slot check). */
  toneWord?: string;
}

const DONE = new Set(["writeback_succeeded", "writeback_verified"]);

/** The only event types that may be shown as a completed TMS action. */
export function isConfirmedWrite(type: string): boolean {
  return DONE.has(type);
}

/** C6.6 category table. The server sends `category`; this is the same table for the mock and as a fallback. */
const CATEGORY: Record<string, TimelineCategory> = {
  ndr_received: "ingest",
  auto_start: "ingest",
  conversation_started: "conversation",
  conversation_closed: "conversation",
  context_corrupt: "conversation",
  reminder: "conversation",
  intent: "understanding",
  slot_checked: "slot",
  pincode_checked: "slot",
  confirm_back: "confirm",
  write_not_sent: "writeback",
  retry_applied: "retry",
  retry_hook_failed: "retry",
  handoff: "handoff",
  handoff_resumed: "handoff",
  guard_blocked: "safety",
  opt_out: "safety",
  takeover: "ops",
  hand_back: "ops",
  hand_back_applied: "ops",
  ops_message: "ops",
  tms_read_failed: "tms",
};

export function categoryOf(type: string): TimelineCategory {
  if (type.startsWith("writeback_")) return "writeback";
  return CATEGORY[type] ?? "other";
}

export const CATEGORY_LABEL: Record<TimelineCategory, string> = {
  ingest: "Ingest",
  conversation: "Conversation",
  understanding: "Understanding",
  slot: "Checks",
  confirm: "Confirm-back",
  writeback: "Write-back",
  retry: "Retry job",
  handoff: "Handoff",
  safety: "Safety",
  ops: "Desk",
  tms: "TMS",
  other: "Other",
};

const ACTION_LABEL: Record<string, string> = {
  reattempt: "Re-attempt",
  address: "Address",
  prepaid: "Prepaid switch",
  rto: "Return to origin",
  opt_out: "Opt-out",
};

export function actionName(a: unknown): string {
  return typeof a === "string" ? ACTION_LABEL[a] ?? a.replace(/_/g, " ") : "Write";
}

function str(v: unknown): string | null {
  if (v == null) return null;
  if (typeof v === "string") return v;
  if (typeof v === "number" || typeof v === "boolean") return String(v);
  return null;
}

function num(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

const words = (s: string) => s.replace(/_/g, " ");

/**
 * Human summary of a write-back payload. Address payloads arrive masked (C6.1: line1 and
 * landmark as mask tokens, pincode cut to "560***"); only city and pincode are shown.
 */
export function payloadSummary(action: unknown, payload: unknown): string | null {
  if (!payload || typeof payload !== "object") return null;
  const p = payload as Record<string, unknown>;
  if (action === "reattempt" && typeof p.date === "string") return formatSlotDate(p.date, str(p.slot));
  if (action === "address") {
    const parts = [str(p.city), str(p.pincode)].filter(Boolean);
    return parts.length ? parts.join(" ") : "Address (masked)";
  }
  if (action === "rto" && typeof p.reason === "string") return reasonLabel(p.reason);
  return null;
}

const LANDED: Record<string, string> = {
  no: "No, nothing reached the TMS",
  unknown: "Unknown, may have landed",
};

function writeFields(d: Record<string, unknown>): TraceField[] {
  const out: TraceField[] = [];
  const summary = payloadSummary(d.action, d.payload);
  if (summary) out.push({ label: "Payload", value: summary });
  const key = str(d.idempotency_key);
  if (key) out.push({ label: "Key", value: key, code: true, full: key });
  const attempts = num(d.attempts);
  if (attempts != null) out.push({ label: "Attempts", value: String(attempts) });
  if (d.replayed === true) out.push({ label: "Replay", value: "TMS returned idempotent replay" });
  if (d.chaos_lost_response === true) out.push({ label: "Chaos", value: "demo dropped the TMS response on purpose" });
  if (d.via === "retry") out.push({ label: "By", value: "resumed by the retry job" });
  const landed = str(d.landed);
  if (landed) out.push({ label: "Landed", value: LANDED[landed] ?? landed });
  const err = str(d.error);
  if (err) out.push({ label: "Error", value: err });
  return out;
}

const AUTO_START_RESULT: Record<string, string> = {
  started: "Greeted the customer",
  opted_out_tms: "Not greeted: opted out in the TMS",
  opted_out: "Not greeted: opted out here",
  not_open: "Not greeted: NDR already resolved in the TMS",
  expired: "Not greeted: NDR too old",
  error: "Start failed",
};

export function describeEvent(e: TimelineItem): TraceStep {
  const d = e.detail ?? {};
  const msg = num(d.message_id);
  const step = (title: string, tone: TraceTone, fields: TraceField[] = [], toneWord?: string): TraceStep => ({
    title,
    tone,
    fields,
    messageId: msg,
    ...(toneWord ? { toneWord } : {}),
  });
  const why = (k = "reason") => (str(d[k]) ? [{ label: "Why", value: words(str(d[k])!) }] : []);

  switch (e.type) {
    case "ndr_received":
      return step("NDR received", "info", [
        { label: "Reason", value: reasonLabel(str(d.reason_code) ?? "") },
        ...(str(d.courier_remark) ? [{ label: "Courier", value: str(d.courier_remark)! }] : []),
        ...(num(d.attempt_no) != null ? [{ label: "Attempt", value: String(d.attempt_no) }] : []),
        ...(str(d.source) ? [{ label: "Source", value: str(d.source)! }] : []),
        ...(str(d.ndr_id) ? [{ label: "NDR", value: str(d.ndr_id)!, code: true }] : []),
      ]);
    case "auto_start": {
      const result = str(d.result) ?? "";
      const tone: TraceTone = result === "started" ? "info" : result === "error" ? "failed" : "blocked";
      return step(`Auto-start: ${AUTO_START_RESULT[result] ?? words(result)}`, tone, [
        ...(num(d.messages) != null ? [{ label: "Messages", value: String(d.messages) }] : []),
        ...(str(d.tms_status) ? [{ label: "TMS status", value: str(d.tms_status)!, code: true }] : []),
        ...(str(d.error_id) ? [{ label: "Error ref", value: str(d.error_id)!, code: true }] : []),
      ], tone === "blocked" ? "Skipped" : undefined);
    }
    case "conversation_started":
      return step("Conversation started", "info", [
        ...(str(d.language) ? [{ label: "Language", value: str(d.language)! }] : []),
        ...(str(d.channel) ? [{ label: "Channel", value: str(d.channel)! }] : []),
        ...(d.opted_out === true ? [{ label: "Opted out", value: "yes, no messages sent" }] : []),
        ...(d.tms_state_unknown === true ? [{ label: "TMS state", value: "unknown at start (read skipped or failed)" }] : []),
      ]);
    case "intent":
      return step(`Understood: ${words(str(d.intent) ?? "unknown")}`, "info", [
        ...(str(d.source) ? [{ label: "By", value: d.source === "llm" ? "LLM (masked input)" : "rules" }] : []),
      ]);
    case "slot_checked": {
      const result = str(d.result) ?? "";
      const alt = d.alternative as { date?: string; slot?: string } | null | undefined;
      return step(result === "ok" ? "Slot valid" : `Slot refused: ${words(result)}`, result === "ok" ? "info" : "blocked", [
        ...(str(d.date) ? [{ label: "Asked", value: formatSlotDate(str(d.date)!, str(d.slot)) }] : []),
        ...(alt?.date ? [{ label: "Offered", value: formatSlotDate(alt.date, alt.slot ?? null) }] : []),
      ], result === "ok" ? undefined : "Refused");
    }
    case "pincode_checked": {
      const ok = d.valid === true && d.serviceable === true;
      return step(ok ? "Pincode serviceable" : d.valid === false ? "Pincode not valid" : "Pincode not serviceable", ok ? "info" : "blocked", [
        ...(str(d.error) ? [{ label: "Error", value: str(d.error)! }] : []),
      ], ok ? undefined : "Refused");
    }
    case "confirm_back":
      return step(`Confirm-back: ${actionName(d.action)}`, "info", writeFields(d));
    case "writeback_requested":
      return step(`${actionName(d.action)} write requested`, "pending", writeFields(d));
    case "writeback_succeeded":
      return step(`${actionName(d.action)} written to TMS`, "done", writeFields(d));
    case "writeback_verified":
      return step(`${actionName(d.action)} verified by read-back`, "done", writeFields(d));
    case "writeback_unconfirmed":
      return step(`${actionName(d.action)} not confirmed yet`, "pending", [...writeFields(d), ...why()]);
    case "writeback_rejected":
      return step(`${actionName(d.action)} rejected by TMS`, "blocked", writeFields(d));
    case "writeback_failed":
      return step(`${actionName(d.action)} not confirmed yet`, "failed", writeFields(d));
    case "writeback_blocked": {
      const booking = d.tms_booking as { date?: string; slot?: string; count?: number; source?: string } | null | undefined;
      return step(`${actionName(d.action)} blocked`, "blocked", [
        ...writeFields(d),
        ...why(),
        ...(booking?.date ? [{ label: "In TMS", value: formatSlotDate(booking.date, booking.slot ?? null) }] : []),
        ...(num(booking?.count) != null ? [{ label: "Bookings", value: String(booking!.count) }] : []),
        ...(str(booking?.source) ? [{ label: "Seen in", value: words(str(booking!.source)!) }] : []),
        ...(num(d.existing_op) != null ? [{ label: "Existing op", value: `#${d.existing_op}` }] : []),
      ]);
    }
    case "writeback_cancelled":
      return step(`${actionName(d.action)} cancelled before sending`, "blocked", [...writeFields(d), ...why()]);
    case "writeback_gave_up":
      return step(`${actionName(d.action)} retries stopped`, "failed", [
        ...writeFields(d),
        ...(num(d.executions) != null ? [{ label: "Runs", value: String(d.executions) }] : []),
        ...why(),
      ]);
    case "write_not_sent":
      return step("Write not sent", "blocked");
    case "retry_applied":
      return step("Conversation updated by the retry job", "info", [
        ...(num(d.op_id) != null ? [{ label: "Op", value: `#${d.op_id}` }] : []),
      ]);
    case "retry_hook_failed":
      return step("Conversation not updated", "failed", [
        { label: "Means", value: "the booking stands, but the conversation does not know about it" },
        ...(num(d.op_id) != null ? [{ label: "Op", value: `#${d.op_id}` }] : []),
        ...(str(d.error_id) ? [{ label: "Error ref", value: str(d.error_id)!, code: true }] : []),
      ], "Check");
    case "handoff":
      return step("Handed to desk", "human", [
        ...why(),
        ...(d.soft === true ? [{ label: "Soft", value: "agent may resume on a clear answer" }] : []),
      ]);
    case "handoff_resumed":
      return step("Agent resumed", "info", why());
    case "takeover":
      return step(`Taken over by ${str(d.by) ?? "ops"}`, "human");
    case "hand_back":
      return step(`Handed back by ${str(d.by) ?? "ops"}`, "info");
    case "hand_back_applied":
      return step("Agent state reset after hand-back", "info", [
        ...(str(d.from_state) && str(d.to_state) ? [{ label: "State", value: `${d.from_state} to ${d.to_state}` }] : []),
        ...(d.pending_dropped === true ? [{ label: "Pending", value: "unconfirmed proposal dropped" }] : []),
      ]);
    case "ops_message":
      return step(`Desk reply by ${str(d.by) ?? "ops"}`, "human");
    case "reminder":
      return step("Reminder sent", "info");
    case "opt_out":
      return step("Customer opted out", "human", [...(str(d.source) ? [{ label: "Source", value: str(d.source)! }] : [])]);
    case "conversation_closed":
      return step("Conversation closed", "info", why());
    case "guard_blocked":
      return step(d.source === "ops" ? "Desk text blocked by promise guard" : "Reply blocked by promise guard", "blocked", [
        ...(Array.isArray(d.reasons) ? [{ label: "Why", value: (d.reasons as unknown[]).map(String).join(", ") }] : []),
      ], "Not sent");
    case "tms_read_failed":
      return step("TMS read failed", "failed", [
        ...(str(d.call) ? [{ label: "Call", value: str(d.call)!, code: true }] : []),
        ...(num(d.status) != null ? [{ label: "Status", value: String(d.status) }] : []),
        ...(d.skipped === "rate_budget" ? [{ label: "Skipped", value: "rate budget" }] : []),
      ]);
    case "context_corrupt":
      return step("Conversation context reset", "failed");
    default:
      return step(words(String(e.type)), "info");
  }
}

// ---------------------------------------------------------------------------------------------
// Write-back chains (C6.6 "Rendering the write-back chain")

export type ChainStatus = "done" | "pending" | "failed" | "blocked";

export interface ChainStep {
  eventId: number;
  type: string;
  /** Short word for the step strip: Requested, Not confirmed, Written, Verified ... */
  label: string;
  tone: TraceTone;
  at: string;
}

export interface WriteChain {
  key: string;
  action: string;
  payload: unknown;
  opId: number | null;
  steps: ChainStep[];
  status: ChainStatus;
  /** "Written to TMS", "Not confirmed yet" ... never "done" unless succeeded/verified. */
  statusWord: string;
  attempts: number | null;
  replayed: boolean;
  /** C8.5: the demo dropped a 2xx on purpose in this chain (`chaos_lost_response: true`). */
  chaos: boolean;
  landed: string | null;
  viaRetry: boolean;
  lastError: string | null;
  reason: string | null;
  /** retry_applied / retry_hook_failed events for this chain's op. */
  retryNotes: TimelineItem[];
  firstAt: string;
  lastAt: string;
}

export type TraceEntry =
  | { kind: "event"; event: TimelineItem; step: TraceStep }
  | { kind: "chain"; chain: WriteChain; firstEventId: number };

const STEP_LABEL: Record<string, [string, TraceTone]> = {
  writeback_requested: ["Requested", "pending"],
  writeback_unconfirmed: ["Not confirmed", "pending"],
  writeback_failed: ["Not confirmed", "failed"],
  writeback_succeeded: ["Written", "done"],
  writeback_verified: ["Verified", "done"],
  writeback_rejected: ["Rejected", "blocked"],
  writeback_cancelled: ["Cancelled", "blocked"],
  writeback_gave_up: ["Retries stopped", "failed"],
};

function chainStatus(steps: ChainStep[]): [ChainStatus, string] {
  // succeeded/verified are terminal (C3.4): once one appears, the write stands.
  const done = [...steps].reverse().find((s) => s.type === "writeback_succeeded" || s.type === "writeback_verified");
  if (done) return ["done", done.type === "writeback_verified" ? "Verified in TMS" : "Written to TMS"];
  const last = steps[steps.length - 1];
  switch (last?.type) {
    case "writeback_rejected":
      return ["blocked", "Rejected by TMS"];
    case "writeback_cancelled":
      return ["blocked", "Cancelled, not sent"];
    case "writeback_gave_up":
      return ["failed", "Retries stopped, not confirmed"];
    case "writeback_failed":
      return ["failed", "Not confirmed yet"];
    default:
      return ["pending", "Not confirmed yet"];
  }
}

/**
 * Builds the decision trace: events in id order, with every `writeback_*` event that has an
 * `idempotency_key` folded into one chain per key, placed where the chain's first event was.
 * `retry_applied` / `retry_hook_failed` join the chain whose op id they name (op ids come from
 * event details and from the C6.4 `ops` list); otherwise they stay standalone.
 */
export function buildTrace(events: readonly TimelineItem[], ops: readonly OpView[] = []): TraceEntry[] {
  const sorted = [...events].sort((a, b) => a.id - b.id);
  const chains = new Map<string, WriteChain>();
  const keyOfOp = new Map<number, string>();
  for (const op of ops) keyOfOp.set(op.id, op.idempotency_key);
  for (const e of sorted) {
    const k = str(e.detail.idempotency_key);
    const op = num(e.detail.op_id);
    if (k && op != null && e.type.startsWith("writeback_")) keyOfOp.set(op, k);
  }

  const out: TraceEntry[] = [];
  for (const e of sorted) {
    const d = e.detail ?? {};
    const k = str(d.idempotency_key);
    if (k && e.type.startsWith("writeback_") && STEP_LABEL[e.type]) {
      let c = chains.get(k);
      if (!c) {
        c = {
          key: k,
          action: str(d.action) ?? "",
          payload: d.payload,
          opId: null,
          steps: [],
          status: "pending",
          statusWord: "Not confirmed yet",
          attempts: null,
          replayed: false,
          chaos: false,
          landed: null,
          viaRetry: false,
          lastError: null,
          reason: null,
          retryNotes: [],
          firstAt: e.created_at,
          lastAt: e.created_at,
        };
        chains.set(k, c);
        out.push({ kind: "chain", chain: c, firstEventId: e.id });
      }
      const [label, tone] = STEP_LABEL[e.type]!;
      c.steps.push({ eventId: e.id, type: e.type, label, tone, at: e.created_at });
      c.lastAt = e.created_at;
      if (d.payload !== undefined) c.payload = d.payload;
      if (num(d.op_id) != null) c.opId = num(d.op_id);
      if (num(d.attempts) != null) c.attempts = num(d.attempts);
      if (d.replayed === true) c.replayed = true;
      if (d.chaos_lost_response === true) c.chaos = true;
      if (d.via === "retry") c.viaRetry = true;
      if (str(d.landed)) c.landed = str(d.landed);
      if (e.type === "writeback_succeeded" || e.type === "writeback_verified") c.landed = null;
      if ("error" in d) c.lastError = str(d.error);
      if (str(d.reason)) c.reason = str(d.reason);
      continue;
    }
    if (e.type === "retry_applied" || e.type === "retry_hook_failed") {
      const op = num(d.op_id);
      const key = op != null ? keyOfOp.get(op) : undefined;
      const c = key ? chains.get(key) : undefined;
      if (c) {
        c.retryNotes.push(e);
        continue;
      }
    }
    out.push({ kind: "event", event: e, step: describeEvent(e) });
  }
  for (const c of chains.values()) {
    if (c.opId == null) {
      for (const [id, k] of keyOfOp) if (k === c.key) c.opId = id;
    }
    [c.status, c.statusWord] = chainStatus(c.steps);
  }
  return out;
}

/**
 * How a chaos-hit write recovered, in words (C8.5 as built): verified by the interim read-back,
 * or re-sent under the same key and replayed. Never says "done" unless the chain is done.
 */
export function chaosNote(c: Pick<WriteChain, "chaos" | "status" | "replayed" | "steps">): string | null {
  if (!c.chaos) return null;
  if (c.status === "done") {
    const verified = c.steps.some((s) => s.type === "writeback_verified");
    if (verified) return "Demo dropped the TMS response on purpose. The read-back found the booking: verified, one booking.";
    if (c.replayed) return "Demo dropped the TMS response on purpose. Re-sent under the same key; the TMS replayed it: one booking.";
    return "Demo dropped the TMS response on purpose. Recovered under the same key.";
  }
  return "Demo dropped the TMS response on purpose. Not confirmed yet; the same key is kept for the retry.";
}

// ---------------------------------------------------------------------------------------------
// Thread merge (C6.6: by created_at, then message before event, then id)

export type ThreadEntry = { kind: "message"; message: Message } | { kind: "event"; event: TimelineItem };

export function mergeThread(messages: readonly Message[], events: readonly TimelineItem[]): ThreadEntry[] {
  const all: ThreadEntry[] = [
    ...messages.map((message) => ({ kind: "message" as const, message })),
    ...events.map((event) => ({ kind: "event" as const, event })),
  ];
  const at = (x: ThreadEntry) => Date.parse(x.kind === "message" ? x.message.created_at : x.event.created_at);
  const id = (x: ThreadEntry) => (x.kind === "message" ? x.message.id : x.event.id);
  return all.sort((a, b) => at(a) - at(b) || (a.kind === b.kind ? 0 : a.kind === "message" ? -1 : 1) || id(a) - id(b));
}

/** Events worth a one-line marker inside the conversation thread (the rest live in the trace). */
const THREAD_MARKERS = new Set([
  "takeover",
  "hand_back",
  "handoff",
  "handoff_resumed",
  "writeback_succeeded",
  "writeback_verified",
  "writeback_unconfirmed",
  "writeback_failed",
  "writeback_rejected",
  "writeback_blocked",
  "writeback_gave_up",
  "guard_blocked",
  "opt_out",
  "conversation_closed",
  "retry_hook_failed",
]);

export function isThreadMarker(type: string): boolean {
  return THREAD_MARKERS.has(type);
}
