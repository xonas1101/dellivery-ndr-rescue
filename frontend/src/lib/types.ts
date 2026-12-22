// Shared vocabulary, copied from docs/CONTRACTS.md v1.3.1.
// - C3.2: Conversation.state, Conversation.outcome, Conversation.language, channel
// - C3.3: Message.role
// - C3.4: WritebackOp.status and write-back actions
// - C3.5: TimelineEvent.type
//
// The *shapes* below (ConversationSummary, ConversationDetail, ThreadItem) are PROVISIONAL:
// the console API contract (C6, task B-09) is not published yet. F-02 replaces these shapes
// with the C6 payloads verbatim; the vocabularies above stay.

export const LANGUAGES = ["en", "hi", "hinglish", "ta"] as const;
export type Language = (typeof LANGUAGES)[number];

export const STATES = [
  "OPENED",
  "COLLECTING",
  "AWAITING_CONFIRMATION",
  "RESOLVED",
  "HANDOFF",
  "CLOSED",
] as const;
export type ConversationState = (typeof STATES)[number];

export const OUTCOMES = [
  "reattempt",
  "address_update",
  "prepaid",
  "rto",
  "opt_out",
  "closed",
  "handoff",
  "no_reply",
] as const;
export type Outcome = (typeof OUTCOMES)[number];

export type Channel = "eval" | "web";

export const MESSAGE_ROLES = ["customer", "agent", "ops", "system"] as const;
export type MessageRole = (typeof MESSAGE_ROLES)[number];

export const WRITEBACK_ACTIONS = ["reattempt", "address", "prepaid", "rto", "opt_out"] as const;
export type WritebackAction = (typeof WRITEBACK_ACTIONS)[number];

export const OP_STATUSES = ["pending", "succeeded", "verified", "rejected", "failed"] as const;
export type OpStatus = (typeof OP_STATUSES)[number];

export const REASON_CODES = [
  "CUSTOMER_NOT_REACHABLE",
  "ADDRESS_ISSUE",
  "FUTURE_DELIVERY_REQUESTED",
  "CUSTOMER_REFUSED",
  "COD_NOT_READY",
] as const;
export type ReasonCode = (typeof REASON_CODES)[number];

export const TIMELINE_EVENT_TYPES = [
  "ndr_received",
  "conversation_started",
  "intent",
  "slot_checked",
  "pincode_checked",
  "confirm_back",
  "writeback_requested",
  "writeback_succeeded",
  "writeback_verified",
  "writeback_rejected",
  "writeback_failed",
  "writeback_unconfirmed",
  "writeback_blocked",
  "writeback_cancelled",
  "writeback_gave_up",
  "handoff",
  "handoff_resumed",
  "write_not_sent",
  "context_corrupt",
  "reminder",
  "opt_out",
  "conversation_closed",
  "guard_blocked",
  "tms_read_failed",
  "takeover",
  "hand_back",
] as const;
export type TimelineEventType = (typeof TIMELINE_EVENT_TYPES)[number];

/** C3.5: `detail_json` is an object; consumers ignore unknown keys. */
export type EventDetail = Record<string, unknown>;

export interface TimelineEvent {
  id: number;
  type: TimelineEventType;
  /** ISO 8601, aware UTC (C3.1). */
  created_at: string;
  detail: EventDetail;
}

export interface Message {
  id: number;
  role: MessageRole;
  language: Language | null;
  text: string;
  created_at: string;
  /** PROVISIONAL: ops user label on `ops` messages. */
  author?: string | null;
}

/** PROVISIONAL (C6 pending): one inbox row. No phone, no address line, no API key. */
export interface ConversationSummary {
  id: string;
  awb: string;
  brand: string;
  reason_code: ReasonCode | string;
  channel: Channel;
  state: ConversationState;
  outcome: Outcome | null;
  language: Language;
  agent_paused: boolean;
  taken_over_by: string | null;
  cod_amount: number | null;
  /** NDR attempted_at (TMS), ISO UTC. */
  ndr_at: string;
  created_at: string;
  first_contact_at: string | null;
  last_customer_at: string | null;
  last_agent_at: string | null;
  resolved_at: string | null;
  /** Last message preview, already masked server-side. */
  preview: string | null;
  preview_role: MessageRole | null;
  preview_language: Language | null;
}

/** PROVISIONAL (C6 pending): shipment facts shown in the detail pane, masked. */
export interface ShipmentFacts {
  awb: string;
  brand: string;
  reason_code: string;
  courier_remark: string | null;
  attempt_no: number;
  payment_mode: string;
  cod_amount: number | null;
  city: string | null;
  /** Masked by the server, e.g. "1100••". */
  pincode_masked: string | null;
  tms_status: string | null;
  next_attempt: { date: string; slot: string } | null;
}

export interface ConversationDetail {
  summary: ConversationSummary;
  shipment: ShipmentFacts;
  messages: Message[];
  events: TimelineEvent[];
}

export interface InboxFilters {
  state?: ConversationState | "needs_human" | "open";
  reason?: string;
  language?: Language;
  brand?: string;
  slaBreach?: boolean;
}
