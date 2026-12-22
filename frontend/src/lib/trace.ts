import { formatSlotDate, reasonLabel } from "./format";
import type { TimelineEvent, TimelineEventType } from "./types";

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

const DONE: ReadonlySet<TimelineEventType> = new Set(["writeback_succeeded", "writeback_verified"]);

/** The only event types that may be shown as a completed TMS action. */
export function isConfirmedWrite(type: TimelineEventType): boolean {
  return DONE.has(type);
}

const ACTION_LABEL: Record<string, string> = {
  reattempt: "Re-attempt",
  address: "Address",
  prepaid: "Prepaid switch",
  rto: "Return to origin",
  opt_out: "Opt-out",
};

function str(v: unknown): string | null {
  if (v == null) return null;
  if (typeof v === "string") return v;
  if (typeof v === "number" || typeof v === "boolean") return String(v);
  return null;
}

function num(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

function actionLabel(d: Record<string, unknown>): string {
  const a = str(d.action);
  return a ? ACTION_LABEL[a] ?? a : "Write";
}

/** Human summary of a write-back payload. Address payloads arrive masked (C6); we show only city/pincode. */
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

function writeFields(d: Record<string, unknown>): TraceField[] {
  const out: TraceField[] = [];
  const summary = payloadSummary(d.action, d.payload);
  if (summary) out.push({ label: "Payload", value: summary });
  const key = str(d.idempotency_key);
  if (key) out.push({ label: "Key", value: key, code: true, full: key });
  const attempts = num(d.attempts);
  if (attempts != null) out.push({ label: "Attempts", value: String(attempts) });
  if (d.replayed === true) out.push({ label: "Replay", value: "TMS returned idempotent replay" });
  const landed = str(d.landed);
  if (landed) out.push({ label: "Landed", value: landed === "no" ? "No, nothing reached the TMS" : "Unknown, may have landed" });
  const err = str(d.error);
  if (err) out.push({ label: "Error", value: err });
  return out;
}

export function describeEvent(e: TimelineEvent): TraceStep {
  const d = e.detail ?? {};
  const msg = num(d.message_id);
  const step = (title: string, tone: TraceTone, fields: TraceField[] = [], toneWord?: string): TraceStep => ({
    title,
    tone,
    fields,
    messageId: msg,
    ...(toneWord ? { toneWord } : {}),
  });

  switch (e.type) {
    case "ndr_received":
      return step("NDR received", "info", [
        { label: "Reason", value: reasonLabel(str(d.reason_code) ?? "") },
        ...(str(d.courier_remark) ? [{ label: "Courier", value: str(d.courier_remark)! }] : []),
        ...(num(d.attempt_no) != null ? [{ label: "Attempt", value: String(d.attempt_no) }] : []),
        ...(str(d.source) ? [{ label: "Source", value: str(d.source)! }] : []),
      ]);
    case "conversation_started":
      return step("Conversation started", "info", [
        ...(str(d.language) ? [{ label: "Language", value: str(d.language)! }] : []),
        ...(str(d.channel) ? [{ label: "Channel", value: str(d.channel)! }] : []),
        ...(d.opted_out === true ? [{ label: "Opted out", value: "yes, no messages sent" }] : []),
      ]);
    case "intent":
      return step(`Understood: ${str(d.intent) ?? "unknown"}`, "info", [
        ...(str(d.source) ? [{ label: "By", value: d.source === "llm" ? "LLM (masked input)" : "rules" }] : []),
      ]);
    case "slot_checked": {
      const result = str(d.result) ?? "";
      const alt = d.alternative as { date?: string; slot?: string } | null | undefined;
      return step(result === "ok" ? "Slot valid" : `Slot refused: ${result.replace(/_/g, " ")}`, result === "ok" ? "info" : "blocked", [
        ...(str(d.date) ? [{ label: "Asked", value: formatSlotDate(str(d.date)!, str(d.slot)) }] : []),
        ...(alt?.date ? [{ label: "Offered", value: formatSlotDate(alt.date, alt.slot ?? null) }] : []),
      ], result === "ok" ? undefined : "Refused");
    }
    case "pincode_checked": {
      const ok = d.valid === true && d.serviceable === true;
      return step(ok ? "Pincode serviceable" : "Pincode not serviceable", ok ? "info" : "blocked", [
        ...(str(d.error) ? [{ label: "Error", value: str(d.error)! }] : []),
      ], ok ? undefined : "Refused");
    }
    case "confirm_back":
      return step(`Confirm-back: ${actionLabel(d)}`, "info", writeFields(d));
    case "writeback_requested":
      return step(`${actionLabel(d)} write requested`, "pending", writeFields(d));
    case "writeback_succeeded":
      return step(`${actionLabel(d)} written to TMS`, "done", writeFields(d));
    case "writeback_verified":
      return step(`${actionLabel(d)} verified by read-back`, "done", writeFields(d));
    case "writeback_unconfirmed":
      return step(`${actionLabel(d)} not confirmed yet`, "pending", [
        ...writeFields(d),
        ...(str(d.reason) ? [{ label: "Why", value: str(d.reason)!.replace(/_/g, " ") }] : []),
      ]);
    case "writeback_rejected":
      return step(`${actionLabel(d)} rejected by TMS`, "blocked", writeFields(d));
    case "writeback_failed":
      return step(`${actionLabel(d)} write failed`, "failed", writeFields(d));
    case "writeback_blocked": {
      const booking = d.tms_booking as { date?: string; slot?: string } | null | undefined;
      return step(`${actionLabel(d)} blocked`, "blocked", [
        ...writeFields(d),
        ...(str(d.reason) ? [{ label: "Why", value: str(d.reason)!.replace(/_/g, " ") }] : []),
        ...(booking?.date ? [{ label: "In TMS", value: formatSlotDate(booking.date, booking.slot ?? null) }] : []),
      ]);
    }
    case "writeback_cancelled":
      return step(`${actionLabel(d)} cancelled before sending`, "blocked", [
        ...writeFields(d),
        ...(str(d.reason) ? [{ label: "Why", value: str(d.reason)!.replace(/_/g, " ") }] : []),
      ]);
    case "writeback_gave_up":
      return step(`${actionLabel(d)} retries stopped`, "failed", [
        ...writeFields(d),
        ...(num(d.executions) != null ? [{ label: "Runs", value: String(d.executions) }] : []),
        ...(str(d.reason) ? [{ label: "Why", value: str(d.reason)!.replace(/_/g, " ") }] : []),
      ]);
    case "write_not_sent":
      return step("Write not sent", "blocked");
    case "handoff":
      return step("Handed to desk", "human", [
        ...(str(d.reason) ? [{ label: "Why", value: str(d.reason)!.replace(/_/g, " ") }] : []),
        ...(d.soft === true ? [{ label: "Soft", value: "agent may resume on a clear answer" }] : []),
      ]);
    case "handoff_resumed":
      return step("Agent resumed", "info");
    case "takeover":
      return step(`Taken over by ${str(d.by) ?? "ops"}`, "human");
    case "hand_back":
      return step(`Handed back by ${str(d.by) ?? "ops"}`, "info");
    case "reminder":
      return step("Reminder sent", "info");
    case "opt_out":
      return step("Customer opted out", "human", [
        ...(str(d.source) ? [{ label: "Source", value: str(d.source)! }] : []),
      ]);
    case "conversation_closed":
      return step("Conversation closed", "info", [
        ...(str(d.reason) ? [{ label: "Why", value: str(d.reason)!.replace(/_/g, " ") }] : []),
      ]);
    case "guard_blocked":
      return step("Reply blocked by promise guard", "blocked", [
        ...(Array.isArray(d.reasons) ? [{ label: "Why", value: (d.reasons as unknown[]).map(String).join(", ") }] : []),
      ], "Not sent");
    case "tms_read_failed":
      return step("TMS read failed", "failed", [
        ...(str(d.call) ? [{ label: "Call", value: str(d.call)!, code: true }] : []),
        ...(num(d.status) != null ? [{ label: "Status", value: String(d.status) }] : []),
      ]);
    case "context_corrupt":
      return step("Conversation context reset", "failed");
    default:
      return step(String(e.type).replace(/_/g, " "), "info");
  }
}
