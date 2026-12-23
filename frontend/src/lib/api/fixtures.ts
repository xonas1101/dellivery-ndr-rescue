// Verbatim examples from docs/CONTRACTS.md v2.3 (F-02 AC3, F-03). Each constant names its source.
// Do not edit these to suit the UI: if the contract changes, copy the new example here.

import type {
  ChangesResponse,
  ControlResponse,
  ConversationDetail,
  InboxPage,
  MessagesPage,
  MetricsResponse,
  OpsSendResponse,
  TimelinePage,
  TmsHealthResponse,
} from "../types";

/** C6.3 "Response 200". */
export const C6_3_INBOX: InboxPage = {
  items: [
    {
      id: "6f1c2a9e-3b4d-4e5f-8a7b-9c0d1e2f3a4b",
      awb: "DLVSAMPLE100042",
      brand: "UrbanKurta",
      reason_code: "CUSTOMER_NOT_REACHABLE",
      channel: "web",
      tenant: "a1b2c3d4e5f6",
      state: "HANDOFF",
      outcome: "handoff",
      language: "hinglish",
      agent_paused: false,
      taken_over_by: null,
      needs_human: true,
      opted_out: false,
      customer_initials: "D. C.",
      cod_amount: 1499,
      cod_and_rto_cost_at_risk_inr: 1674,
      last_message: { role: "agent", text: "Abhi confirm nahi ho paya. Hamari team aapse sampark karegi.", created_at: "2026-12-23T04:20:05Z" },
      writeback: { latest_action: "reattempt", latest_status: "pending", unresolved_ops: 1 },
      created_at: "2026-12-23T04:15:00Z",
      first_contact_at: "2026-12-23T04:15:01Z",
      last_customer_at: "2026-12-23T04:19:40Z",
      resolved_at: null,
      last_activity_at: "2026-12-23T04:20:05Z",
      sla: {
        first_contact: "met",
        first_contact_due_at: "2026-12-23T04:40:00Z",
        resolve: "pending",
        resolve_due_at: "2026-12-23T06:15:01Z",
        breached: false,
      },
    },
  ],
  page: 1,
  per_page: 50,
  total: 1,
  next_page: null,
  counts: { open: 1, needs_human: 1, taken_over: 0, sla_breached: 0 },
  cursor: "m120-e340",
};

/** C6.4 "Response 200". */
export const C6_4_DETAIL: ConversationDetail = {
  id: "6f1c2a9e-3b4d-4e5f-8a7b-9c0d1e2f3a4b",
  awb: "DLVSAMPLE100042",
  brand: "UrbanKurta",
  reason_code: "CUSTOMER_NOT_REACHABLE",
  channel: "web",
  tenant: "a1b2c3d4e5f6",
  state: "HANDOFF",
  outcome: "handoff",
  outcome_detail: {},
  language: "hinglish",
  agent_paused: false,
  taken_over_by: null,
  needs_human: true,
  opted_out: false,
  customer_initials: "D. C.",
  cod_amount: 1499,
  cod_and_rto_cost_at_risk_inr: 1674,
  last_message: { role: "agent", text: "Abhi confirm nahi ho paya. Hamari team aapse sampark karegi.", created_at: "2026-12-23T04:20:05Z" },
  writeback: { latest_action: "reattempt", latest_status: "pending", unresolved_ops: 1 },
  created_at: "2026-12-23T04:15:00Z",
  first_contact_at: "2026-12-23T04:15:01Z",
  last_customer_at: "2026-12-23T04:19:40Z",
  resolved_at: null,
  last_activity_at: "2026-12-23T04:20:05Z",
  reminder_sent_at: null,
  sla: { first_contact: "met", first_contact_due_at: "2026-12-23T04:40:00Z", resolve: "pending", resolve_due_at: "2026-12-23T06:15:01Z", breached: false },
  shipment: {
    awb: "DLVSAMPLE100042",
    ndr_id: "NDR-000042",
    brand: "UrbanKurta",
    reason_code: "CUSTOMER_NOT_REACHABLE",
    courier_remark: "Phone switched off, no answer at door",
    attempt_no: 1,
    attempted_at: "2026-12-23T03:40:00Z",
    payment_mode: "COD",
    cod_amount: 1499,
    tms_status: "NDR",
    preferred_language: "hi",
    customer: { initials: "D. C.", phone: "••••••0000" },
    address: { line1: "[HOUSE_1], [ADDR_1]", city: "Bengaluru", pincode: "560***" },
    items: [{ sku: "UK-KRT-M", name: "Cotton kurta", qty: 1 }],
  },
  ops: [
    {
      id: 17,
      action: "reattempt",
      payload: { date: "2026-12-24", slot: "morning" },
      status: "pending",
      not_sent: false,
      attempts: 2,
      executions: 1,
      idempotency_key: "ndr-3f9a0c2b7d1e4a5b6c7d8e9f0a1b2c3d4e5f60718293a4b5c6d7e8f9a0b1c2d3",
      next_retry_at: "2026-12-23T04:20:35Z",
      last_error: "write outcome unknown at the deadline",
      created_at: "2026-12-23T04:19:41Z",
      updated_at: "2026-12-23T04:20:05Z",
    },
  ],
  other_conversations: [],
  cursor: "m120-e340",
};

/** C6.5 GET "Response 200". */
export const C6_5_MESSAGES: MessagesPage = {
  items: [
    { id: 118, role: "agent", text: "Namaste! Aapka UrbanKurta order deliver nahi ho paya. Kab deliver karein?", language: "hinglish", created_at: "2026-12-23T04:15:01Z", author: null, delivered: true },
    { id: 119, role: "customer", text: "kal subah", language: "hinglish", created_at: "2026-12-23T04:19:40Z", author: null, delivered: true },
    { id: 120, role: "ops", text: "Hamari team aapka message dekh rahi hai.", language: null, created_at: "2026-12-23T04:25:00Z", author: "ops", delivered: true },
  ],
  next_after_id: null,
  cursor: "m120-e340",
};

/** C6.5 POST "Response 201". */
export const C6_5_SEND: OpsSendResponse = {
  message: { id: 120, role: "ops", text: "Hamari team aapka message dekh rahi hai.", language: null, created_at: "2026-12-23T04:25:00Z", author: "ops", delivered: true },
  delivered: true,
  warnings: [],
};

const KEY = "ndr-3f9a0c2b7d1e4a5b6c7d8e9f0a1b2c3d4e5f60718293a4b5c6d7e8f9a0b1c2d3";
const CID = "6f1c2a9e-3b4d-4e5f-8a7b-9c0d1e2f3a4b";

/** C6.6 "Response 200". */
export const C6_6_TIMELINE: TimelinePage = {
  items: [
    { id: 331, type: "ndr_received", category: "ingest", conversation_id: null, created_at: "2026-12-23T04:15:00Z", detail: { ndr_id: "NDR-000042", reason_code: "CUSTOMER_NOT_REACHABLE", courier_remark: "Phone switched off, no answer at door", attempt_no: 1, source: "demo" } },
    { id: 332, type: "conversation_started", category: "conversation", conversation_id: CID, created_at: "2026-12-23T04:15:01Z", detail: { channel: "web", language: "hinglish", opted_out: false, tms_state_unknown: false } },
    { id: 333, type: "intent", category: "understanding", conversation_id: CID, created_at: "2026-12-23T04:19:40Z", detail: { intent: "reschedule", language: "hinglish", source: "rules", message_id: 119 } },
    { id: 334, type: "slot_checked", category: "slot", conversation_id: CID, created_at: "2026-12-23T04:19:40Z", detail: { date: "2026-12-24", slot: "morning", result: "ok", alternative: null } },
    { id: 335, type: "confirm_back", category: "confirm", conversation_id: CID, created_at: "2026-12-23T04:19:40Z", detail: { action: "reattempt", payload: { date: "2026-12-24", slot: "morning" }, message_id: 120 } },
    { id: 336, type: "writeback_requested", category: "writeback", conversation_id: CID, created_at: "2026-12-23T04:19:41Z", detail: { action: "reattempt", payload: { date: "2026-12-24", slot: "morning" }, idempotency_key: KEY } },
    { id: 337, type: "writeback_unconfirmed", category: "writeback", conversation_id: CID, created_at: "2026-12-23T04:20:05Z", detail: { action: "reattempt", payload: { date: "2026-12-24", slot: "morning" }, idempotency_key: KEY, attempts: 2, error: "write outcome unknown at the deadline", deadline_s: 25.0, reason: "deadline", op_id: 17, landed: "unknown" } },
    { id: 338, type: "handoff", category: "handoff", conversation_id: CID, created_at: "2026-12-23T04:20:05Z", detail: { reason: "write_unconfirmed", status: "unconfirmed", op_id: 17 } },
    { id: 340, type: "writeback_succeeded", category: "writeback", conversation_id: CID, created_at: "2026-12-23T04:20:36Z", detail: { action: "reattempt", payload: { date: "2026-12-24", slot: "morning" }, idempotency_key: KEY, attempts: 3, error: null, replayed: true, via: "retry" } },
  ],
  next_after_id: null,
  cursor: "m120-e340",
};

/** C6.7 "Response 200" (also for hand-back). */
export const C6_7_CONTROL: ControlResponse = {
  id: "6f1c2a9e-3b4d-4e5f-8a7b-9c0d1e2f3a4b",
  state: "HANDOFF",
  agent_paused: true,
  taken_over_by: "ops",
  needs_human: false,
};

/** C6.8 "Response 200". */
export const C6_8_METRICS: MetricsResponse = {
  window: { since: null, until: "2026-12-23T06:00:00Z", channel: null, tenant: null },
  funnel: { ndrs_ingested: 40, conversations: 38, contacted: 37, replied: 30, outcome_collected: 24, rescued: 21 },
  outcomes: { reattempt: 12, address_update: 5, prepaid: 4, rto: 3, opt_out: 2, closed: 1, handoff: 4, no_reply: 2, none: 5 },
  rto_requested_rate: 0.079,
  reattempt_success: null,
  reattempt_success_note: "needs delivery results from the TMS; not available in the sandbox",
  median_time_to_resolve_s: 312.0,
  first_contact_within_30m: 0.973,
  first_contact_from_ingest_within_30m: 1.0,
  reply_rate: 0.811,
  handoffs: 4,
  handoff_reasons: { write_unconfirmed: 2, unclear: 1, duplicate_blocked: 1 },
  cost: { llm_inr: 1.84, messaging_inr: 0.0, inr_per_rescue: 0.088 },
  writeback: { ops: { pending: 1, succeeded: 20, verified: 3, rejected: 1, failed: 0 }, blocked_duplicates: 1, duplicate_reattempt_ndrs: 0, resumed_ok: 2 },
  targets: { reattempt_success: 0.7, median_time_to_resolve_s: 7200, first_contact_within_30m: 0.95, first_contact_from_ingest_within_30m: 0.95, inr_per_rescue: 10, duplicate_reattempt_ndrs: 0 },
  assumptions: { rto_cost_inr: 175, message_cost_inr: 0.0, rescued: "reattempt, address_update or prepaid written to the TMS", rto_requested_rate: "customers who chose RTO / conversations started; not the actual RTO rate" },
};

/** C6.9 "Response 200" (contract v2.6). */
export const C6_9_TMS_HEALTH: TmsHealthResponse = {
  tenants: [
    {
      tenant: "a1b2c3d4e5f6",
      role: "ours",
      requests: 212,
      retries: 9,
      rate_limited: 1,
      server_errors: 7,
      network_errors: 1,
      replays: 3,
      budget_skips: 4,
      pincode_cache_hits: 11,
      last_error_at: "2026-12-23T05:58:10Z",
      last_error_status: 500,
      limiter: { capacity: 28, free: 19, paused_until: null, write_waiters: 0 },
    },
    {
      tenant: "0f9e8d7c6b5a",
      role: "eval",
      requests: 3,
      retries: 0,
      rate_limited: 0,
      server_errors: 0,
      network_errors: 0,
      replays: 0,
      budget_skips: 0,
      pincode_cache_hits: 0,
      last_error_at: null,
      last_error_status: null,
      limiter: { capacity: 28, free: 25, paused_until: null, write_waiters: 0 },
    },
  ],
  since: "2026-12-23T04:00:00Z",
  generated_at: "2026-12-23T06:00:00Z",
};

/** C6.9 "Before the first TMS call of the process". */
export const C6_9_TMS_HEALTH_EMPTY: TmsHealthResponse = {
  tenants: [],
  since: "2026-12-23T04:00:00Z",
  generated_at: "2026-12-23T04:00:05Z",
};

/** C7.1 example frame (text/event-stream). */
export const C7_1_FRAME =
  'id: m121-e340\nevent: message\ndata: {"id": 121, "conversation_id": "6f1c2a9e-3b4d-4e5f-8a7b-9c0d1e2f3a4b", "role": "customer", "text": "haan sahi hai", "language": "hinglish", "created_at": "2026-12-23T04:26:00Z", "author": null, "delivered": true}\n\n';

/** C7.2 "Response 200". */
export const C7_2_CHANGES: ChangesResponse = {
  items: [
    { event: "message", id: "m121-e340", data: { id: 121, conversation_id: "6f1c2a9e-3b4d-4e5f-8a7b-9c0d1e2f3a4b", role: "customer", text: "haan sahi hai", language: "hinglish", created_at: "2026-12-23T04:26:00Z", author: null, delivered: true } },
  ],
  cursor: "m121-e340",
  more: false,
};

/** C6.2 example error body. */
export const C6_2_PROMISE_BLOCKED = { detail: "promise_blocked", reasons: ["discount"] };

/** C6.2 error bodies for the F-03 flows (shape per the C6.2 table; `detail` plus listed extras). */
export const C6_2_ERRORS = {
  eval_read_only: { status: 409, body: { detail: "eval_conversation_read_only" } },
  closed: { status: 409, body: { detail: "conversation_closed" } },
  opted_out: { status: 409, body: { detail: "opted_out" } },
  not_taken_over: { status: 409, body: { detail: "not_taken_over" } },
  taken_over_by_other: { status: 409, body: { detail: "taken_over_by_other", taken_over_by: "Fatima K." } },
  invalid_request: { status: 422, body: { detail: "invalid_request" } },
  promise_blocked: { status: 422, body: C6_2_PROMISE_BLOCKED },
  internal_error: { status: 500, body: { detail: "internal_error", error_id: "9f3c2a1b7e4d" } },
  busy: { status: 503, body: { detail: "conversation_busy" }, headers: { "Retry-After": "5" } },
  csrf: { status: 403, body: { detail: "csrf_rejected" } },
} as const;
