// Shared vocabulary and payload shapes, copied from docs/CONTRACTS.md v2.3.
// - C3.2: Conversation.state, Conversation.outcome, Conversation.language, channel
// - C3.3: Message.role
// - C3.4: WritebackOp.status and write-back actions
// - C3.5: TimelineEvent.type
// - C6.3-C6.8: console API payloads; C7: live update events
//
// Field names are exactly the contract's. Consumers ignore unknown keys and unknown event
// types (C6.6), so string unions below are widened with `string` where the server may add values.

export const LANGUAGES = ["en", "hi", "hinglish", "ta"] as const;
export type Language = (typeof LANGUAGES)[number];

export const STATES = ["OPENED", "COLLECTING", "AWAITING_CONFIRMATION", "RESOLVED", "HANDOFF", "CLOSED"] as const;
export type ConversationState = (typeof STATES)[number];

export const OUTCOMES = ["reattempt", "address_update", "prepaid", "rto", "opt_out", "closed", "handoff", "no_reply"] as const;
export type Outcome = (typeof OUTCOMES)[number];

export const CHANNELS = ["eval", "web"] as const;
export type Channel = (typeof CHANNELS)[number];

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
  "auto_start",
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
  "ops_message",
  "tms_read_failed",
  "retry_applied",
  "retry_hook_failed",
  "takeover",
  "hand_back",
  "hand_back_applied",
] as const;
export type TimelineEventType = (typeof TIMELINE_EVENT_TYPES)[number];

/** C6.6 `category`, computed by the server. */
export const TIMELINE_CATEGORIES = [
  "ingest",
  "conversation",
  "understanding",
  "slot",
  "confirm",
  "writeback",
  "retry",
  "handoff",
  "safety",
  "ops",
  "tms",
  "other",
] as const;
export type TimelineCategory = (typeof TIMELINE_CATEGORIES)[number];

export type SlaPart = "met" | "breached" | "pending" | "n/a";

/** C6.3 `sla`. */
export interface Sla {
  first_contact: SlaPart;
  first_contact_due_at: string | null;
  resolve: SlaPart;
  resolve_due_at: string | null;
  breached: boolean;
}

/** C6.3 `last_message`: newest message, masked, cut to 140 characters. */
export interface LastMessage {
  role: MessageRole;
  text: string;
  created_at: string;
}

/** C6.3 `writeback`. */
export interface WritebackSummary {
  latest_action: WritebackAction | string | null;
  latest_status: OpStatus | string | null;
  unresolved_ops: number;
}

/** C6.3 inbox item (also the C7 `conversation` event payload). */
export interface InboxItem {
  id: string;
  awb: string;
  brand: string;
  reason_code: ReasonCode | string;
  channel: Channel;
  tenant: string;
  state: ConversationState;
  outcome: Outcome | null;
  language: Language;
  agent_paused: boolean;
  taken_over_by: string | null;
  needs_human: boolean;
  opted_out: boolean;
  customer_initials: string | null;
  cod_amount: number | null;
  cod_and_rto_cost_at_risk_inr: number;
  last_message: LastMessage | null;
  writeback: WritebackSummary;
  created_at: string;
  first_contact_at: string | null;
  last_customer_at: string | null;
  resolved_at: string | null;
  last_activity_at: string;
  sla: Sla;
}

export interface InboxCounts {
  open: number;
  needs_human: number;
  taken_over: number;
  sla_breached: number;
}

/** C6.3 response. */
export interface InboxPage {
  items: InboxItem[];
  page: number;
  per_page: number;
  total: number;
  next_page: number | null;
  counts: InboxCounts;
  cursor: string;
}

export const SORT_KEYS = ["last_activity", "created_at", "cod_and_rto_cost_at_risk_inr", "sla_due"] as const;
export type SortKey = (typeof SORT_KEYS)[number];

/** C6.3 query parameters. List-valued ones are sent comma-separated. */
export interface InboxQuery {
  state?: ConversationState[];
  outcome?: (Outcome | "none")[];
  reason?: string[];
  language?: Language[];
  brand?: string[];
  channel?: Channel[];
  tenant?: string[];
  needs_human?: boolean;
  taken_over?: boolean;
  sla_breach?: boolean;
  awb?: string;
  sort?: SortKey;
  order?: "asc" | "desc";
  page?: number;
  per_page?: number;
}

/** C6.4 `shipment`, masked by the server. */
export interface ShipmentView {
  awb: string;
  ndr_id: string;
  brand: string;
  reason_code: string;
  courier_remark: string | null;
  attempt_no: number;
  attempted_at: string | null;
  payment_mode: string;
  cod_amount: number | null;
  tms_status: string | null;
  preferred_language: Language | null;
  customer: { initials: string | null; phone: string | null };
  address: { line1: string | null; city: string | null; pincode: string | null };
  items: { sku: string; name: string; qty: number }[];
}

/** C6.4 `ops[]`. */
export interface OpView {
  id: number;
  action: WritebackAction | string;
  payload: Record<string, unknown>;
  status: OpStatus | string;
  not_sent: boolean;
  attempts: number;
  executions: number;
  idempotency_key: string;
  next_retry_at: string | null;
  last_error: string | null;
  created_at: string;
  updated_at: string;
}

/** C6.4 response: every inbox item field, plus these. */
export interface ConversationDetail extends InboxItem {
  outcome_detail: Record<string, unknown>;
  reminder_sent_at: string | null;
  shipment: ShipmentView;
  ops: OpView[];
  other_conversations: { id: string; state: ConversationState; created_at: string }[];
  cursor: string;
}

/** C6.9 `tenants[]`: counters of one TMS key since the server process started. */
export interface TmsHealthTenant {
  /** One-way key fingerprint (12 hex), never the key. */
  tenant: string;
  role: "ours" | "eval";
  requests: number;
  retries: number;
  rate_limited: number;
  server_errors: number;
  network_errors: number;
  replays: number;
  budget_skips: number;
  pincode_cache_hits: number;
  last_error_at: string | null;
  /** `null` with a non-null `last_error_at` means a network error. */
  last_error_status: number | null;
  limiter: { capacity: number; free: number; paused_until: string | null; write_waiters: number };
}

/** C6.9 response. */
export interface TmsHealthResponse {
  tenants: TmsHealthTenant[];
  since: string;
  generated_at: string;
}

/** C6.5 message item. */
export interface Message {
  id: number;
  role: MessageRole;
  text: string;
  language: Language | null;
  created_at: string;
  author: string | null;
  /**
   * C6.5 v2.3: whether the message reached the other side. `customer` always true, `system`
   * always false; `agent`/`ops` true only on a demo conversation (or eval agent replies).
   */
  delivered: boolean;
}

export interface MessagesPage {
  items: Message[];
  next_after_id: number | null;
  cursor: string;
}

/** C3.5: `detail` is an object; consumers ignore unknown keys. */
export type EventDetail = Record<string, unknown>;

/** C6.6 timeline item. */
export interface TimelineItem {
  id: number;
  type: TimelineEventType | string;
  category: TimelineCategory | string;
  conversation_id: string | null;
  created_at: string;
  detail: EventDetail;
}

export interface TimelinePage {
  items: TimelineItem[];
  next_after_id: number | null;
  cursor: string;
}

/** C6.7 response (takeover and hand-back). */
export interface ControlResponse {
  id: string;
  state: ConversationState;
  agent_paused: boolean;
  taken_over_by: string | null;
  needs_human: boolean;
}

/** C6.5 POST response (ops composer). */
export interface OpsSendResponse {
  message: Message;
  delivered: boolean;
  warnings: string[];
}

/** C6.8 response. Ratios 0..1, money in rupees. */
export interface MetricsResponse {
  window: { since: string | null; until: string | null; channel: Channel | null; tenant: string | null };
  funnel: {
    ndrs_ingested: number;
    conversations: number;
    contacted: number;
    replied: number;
    outcome_collected: number;
    rescued: number;
  };
  outcomes: Record<string, number>;
  rto_requested_rate: number | null;
  reattempt_success: number | null;
  reattempt_success_note?: string;
  median_time_to_resolve_s: number | null;
  first_contact_within_30m: number | null;
  first_contact_from_ingest_within_30m: number | null;
  reply_rate: number | null;
  handoffs: number;
  handoff_reasons: Record<string, number>;
  cost: { llm_inr: number; messaging_inr: number; inr_per_rescue: number | null };
  writeback: {
    ops: Record<string, number>;
    blocked_duplicates: number;
    duplicate_reattempt_ndrs: number;
    resumed_ok: number;
  };
  targets: Record<string, number>;
  assumptions: Record<string, unknown>;
}

export interface MetricsQuery {
  since?: string;
  until?: string;
  channel?: Channel;
  tenant?: string;
}

/** C7 event kinds. */
export type LiveEvent =
  | { event: "message"; id: string; data: Message & { conversation_id: string } }
  | { event: "timeline"; id: string; data: TimelineItem }
  | { event: "conversation"; id: string; data: InboxItem };

/** C7.2 response. */
export interface ChangesResponse {
  items: LiveEvent[];
  cursor: string;
  more: boolean;
}

// ---------------------------------------------------------------------------------------------
// C8 demo API (CONTRACTS v2.5 C8.1–C8.6). Messages are C6.5 items, masked by the server.

/** C8.1 response. */
export interface DemoConfig {
  enabled: boolean;
  reason_codes: string[];
  languages: Language[];
  min_interval_s: number;
  budget_per_min: number;
  chaos: { lost_response_rate: number };
}

/** C8.2 request. `customer_name` is optional (server default "Demo Customer"). */
export interface DemoCreateRequest {
  reason_code: string;
  language: Language;
  customer_name?: string;
}

/** C8.2 response 201. */
export interface DemoCreateResponse {
  conversation_id: string;
  awb: string;
  language: Language;
  messages: Message[];
}

/** C8.3 request. */
export interface DemoTurnRequest {
  text: string;
}

/** C8.3 response 200 (agent replies of this turn; may be empty). */
export interface DemoTurnResponse {
  messages: Message[];
}

/** C8.4 option. `text` is what the chip sends; `label` is what it shows. */
export interface SlotOption {
  date: string;
  slot: "morning" | "afternoon" | "evening" | string;
  label: string;
  text: string;
}

/** C8.4 response. */
export interface SlotOptionsResponse {
  language: Language;
  options: SlotOption[];
}

/** C8.5 response (GET and POST). */
export interface ChaosResponse {
  lost_response_rate: number;
  scope: string;
}

/** C8.6 response 200. */
export interface RemindResponse {
  messages: Message[];
  reminder_sent_at: string;
}
