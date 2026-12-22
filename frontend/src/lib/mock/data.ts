// Development fixtures for F-01. Vocabularies (states, outcomes, roles, event types and their
// required detail keys) follow docs/CONTRACTS.md v1.3.1 C3.2-C3.5. Record shapes are
// PROVISIONAL until C6 (B-09) is published; F-02 replaces these with verbatim C6 examples.
//
// Agent texts are rendered from backend/app/agent/templates.py and slots.format_date_slot,
// so the scripts match what customers actually see. Brands, AWBs and keys are invented.
// No phone numbers, names or address lines appear: address turns show the server-side
// masking tokens we expect C6 to apply ("[house no.]").

import type {
  ConversationDetail,
  ConversationSummary,
  Language,
  Message,
  MessageRole,
  ShipmentFacts,
  TimelineEvent,
  TimelineEventType,
} from "../types";

/** Frozen clock for the mock: Tue 22 Dec 2026, 15:40 IST. */
export const MOCK_NOW = Date.parse("2026-12-22T10:10:00Z");

const at = (minutesAgo: number) => new Date(MOCK_NOW - minutesAgo * 60_000).toISOString();

const key = (seed: string) => {
  // Deterministic fake 64-hex digest, shaped like the outbox key ("ndr-" + sha256).
  let h = 2166136261;
  let out = "";
  for (let i = 0; out.length < 64; i++) {
    h ^= seed.charCodeAt(i % seed.length) + i;
    h = Math.imul(h, 16777619) >>> 0;
    out += h.toString(16).padStart(8, "0");
  }
  return `ndr-${out.slice(0, 64)}`;
};

interface Draft {
  summary: Omit<ConversationSummary, "preview" | "preview_role" | "preview_language" | "last_customer_at" | "last_agent_at">;
  shipment: Omit<ShipmentFacts, "awb" | "brand" | "reason_code" | "cod_amount">;
  /** [minutesAgo, role, text, language?, author?] */
  thread: [number, MessageRole, string, Language | null, string?][];
  /** [minutesAgo, type, detail]; `message_id: "#n"` refers to the n-th thread message. */
  events: [number, TimelineEventType, Record<string, unknown>][];
}

let msgSeq = 1000;
let evtSeq = 5000;

function build(d: Draft): ConversationDetail {
  const messages: Message[] = d.thread.map(([ago, role, text, language, author]) => ({
    id: ++msgSeq,
    role,
    text,
    language,
    created_at: at(ago),
    author: author ?? null,
  }));
  const events: TimelineEvent[] = d.events.map(([ago, type, detail]) => {
    const resolved = { ...detail };
    if (typeof resolved.message_id === "string" && resolved.message_id.startsWith("#")) {
      resolved.message_id = messages[Number(resolved.message_id.slice(1))]?.id ?? null;
    }
    return { id: ++evtSeq, type, created_at: at(ago), detail: resolved };
  });
  const visible = messages.filter((m) => m.role !== "system");
  const last = visible[visible.length - 1];
  const lastOf = (role: MessageRole) => [...messages].reverse().find((m) => m.role === role)?.created_at ?? null;
  const summary: ConversationSummary = {
    ...d.summary,
    preview: last?.text ?? null,
    preview_role: last?.role ?? null,
    preview_language: last?.language ?? null,
    last_customer_at: lastOf("customer"),
    last_agent_at: lastOf("agent"),
  };
  return {
    summary,
    shipment: {
      awb: d.summary.awb,
      brand: d.summary.brand,
      reason_code: d.summary.reason_code,
      cod_amount: d.summary.cod_amount,
      ...d.shipment,
    },
    messages,
    events,
  };
}

const G_NOT_REACHABLE = {
  en: (b: string) =>
    `Hello from Dellivery. We could not deliver your ${b} order because we could not reach you. When should we deliver again? Please tell us a day (within the next 3 days, not Sunday) and a time: morning, afternoon or evening.`,
  hi: (b: string) =>
    `नमस्ते, Dellivery से। आपसे संपर्क नहीं हो पाया, इसलिए आपका ${b} ऑर्डर डिलीवर नहीं हुआ। हम दोबारा कब डिलीवर करें? अगले 3 दिनों में कोई दिन (रविवार नहीं) और समय बताइए: सुबह, दोपहर या शाम।`,
};

const ndr = (reason: string, remark: string, attempt = 1, source = "poll") => ({
  ndr_id: `NDR-${reason.slice(0, 3)}-${attempt}${remark.length}`,
  reason_code: reason,
  courier_remark: remark,
  attempt_no: attempt,
  source,
});

const started = (language: Language) => ({ channel: "web", language, opted_out: false, tms_state_unknown: false });

// ---------------------------------------------------------------------------------------------
// 1. Hindi: re-attempt booked, lost response on the first try, same key replayed, verified.
const K1 = key("DLVSA4B21907-reattempt-2026-12-24-morning");
const hindiVerified = build({
  summary: {
    id: "6f1c2a9e-4d3b-4b8e-9a51-0c7e2f9d1a01",
    awb: "DLVSA4B21907",
    brand: "Saanjh Living",
    reason_code: "CUSTOMER_NOT_REACHABLE",
    channel: "web",
    state: "RESOLVED",
    outcome: "reattempt",
    language: "hi",
    agent_paused: false,
    taken_over_by: null,
    cod_amount: 1849,
    ndr_at: at(97),
    created_at: at(93),
    first_contact_at: at(93),
    resolved_at: at(76),
  },
  shipment: {
    courier_remark: "Customer phone switched off",
    attempt_no: 1,
    payment_mode: "COD",
    city: "Lucknow",
    pincode_masked: "2260••",
    tms_status: "REATTEMPT_SCHEDULED",
    next_attempt: { date: "2026-12-24", slot: "morning" },
  },
  thread: [
    [93, "agent", G_NOT_REACHABLE.hi("Saanjh Living"), "hi"],
    [81, "customer", "कल नहीं हो पाएगा, परसों सुबह भेज दीजिए", "hi"],
    [81, "agent", "दोबारा डिलीवरी: गुरुवार, 24 दिसंबर, सुबह। सही है?", "hi"],
    [78, "customer", "हाँ, सही है", "hi"],
    [76, "agent", "हो गया। डिलीवरी बुक हो गई: गुरुवार, 24 दिसंबर, सुबह। धन्यवाद!", "hi"],
  ],
  events: [
    [97, "ndr_received", ndr("CUSTOMER_NOT_REACHABLE", "Customer phone switched off")],
    [93, "conversation_started", started("hi")],
    [81, "intent", { intent: "reattempt", language: "hi", source: "rules", message_id: "#1" }],
    [81, "slot_checked", { date: "2026-12-24", slot: "morning", result: "ok", alternative: null }],
    [81, "confirm_back", { action: "reattempt", payload: { date: "2026-12-24", slot: "morning" }, message_id: "#2" }],
    [78, "intent", { intent: "confirm", language: "hi", source: "rules", message_id: "#3" }],
    [78, "writeback_requested", { action: "reattempt", payload: { date: "2026-12-24", slot: "morning" }, idempotency_key: K1 }],
    [76, "writeback_verified", { action: "reattempt", payload: { date: "2026-12-24", slot: "morning" }, idempotency_key: K1, attempts: 2, error: "ReadTimeout" }],
  ],
});

// 2. Tamil: confirm-back sent, waiting for the customer's yes.
const tamilAwaiting = build({
  summary: {
    id: "a2b7e410-91c5-4f0d-8e2a-5d6c3b8f7e02",
    awb: "DLVSA7E05312",
    brand: "Mitti Organics",
    reason_code: "FUTURE_DELIVERY_REQUESTED",
    channel: "web",
    state: "AWAITING_CONFIRMATION",
    outcome: null,
    language: "ta",
    agent_paused: false,
    taken_over_by: null,
    cod_amount: 1299,
    ndr_at: at(52),
    created_at: at(49),
    first_contact_at: at(49),
    resolved_at: null,
  },
  shipment: {
    courier_remark: "Customer asked to come later",
    attempt_no: 1,
    payment_mode: "COD",
    city: "Chennai",
    pincode_masked: "6000••",
    tms_status: "NDR",
    next_attempt: null,
  },
  thread: [
    [49, "agent", "வணக்கம், Dellivery-இலிருந்து. உங்கள் Mitti Organics ஆர்டரை பிறகு டெலிவரி செய்யச் சொன்னீர்கள். எந்த நாள், எந்த நேரம் வசதி? அடுத்த 3 நாட்களில் (ஞாயிறு தவிர) காலை, மதியம் அல்லது மாலை டெலிவரி செய்யலாம்.", "ta"],
    [7, "customer", "வியாழக்கிழமை மாலை கொண்டு வாருங்கள்", "ta"],
    [7, "agent", "மீண்டும் டெலிவரி: வியாழன், 24 டிசம்பர், மாலை. சரியா?", "ta"],
  ],
  events: [
    [52, "ndr_received", ndr("FUTURE_DELIVERY_REQUESTED", "Customer asked to come later")],
    [49, "conversation_started", started("ta")],
    [7, "intent", { intent: "reattempt", language: "ta", source: "rules", message_id: "#1" }],
    [7, "slot_checked", { date: "2026-12-24", slot: "evening", result: "ok", alternative: null }],
    [7, "confirm_back", { action: "reattempt", payload: { date: "2026-12-24", slot: "evening" }, message_id: "#2" }],
  ],
});

// 3. Hinglish: COD not ready, customer asks for a discount and a manager; ops has taken over.
const hinglishTakeover = build({
  summary: {
    id: "c9d04f33-2e81-4a6b-b7c0-1f5e8a2d4c03",
    awb: "DLVSA2C66480",
    brand: "UrbanKettle",
    reason_code: "COD_NOT_READY",
    channel: "web",
    state: "HANDOFF",
    outcome: "handoff",
    language: "hinglish",
    agent_paused: true,
    taken_over_by: "Fatima K.",
    cod_amount: 3499,
    ndr_at: at(68),
    created_at: at(64),
    first_contact_at: at(64),
    resolved_at: null,
  },
  shipment: {
    courier_remark: "Cash not ready",
    attempt_no: 2,
    payment_mode: "COD",
    city: "Jaipur",
    pincode_masked: "3020••",
    tms_status: "NDR",
    next_attempt: null,
  },
  thread: [
    [64, "agent", "Namaste, Dellivery se. Aapka UrbanKettle order cash on delivery hai, aur delivery ke time cash ready nahi tha. Aap nayi delivery ka din aur time chun sakte hain, ya payment link se online pay kar sakte hain. Aap kaunsa option chahenge?", "hinglish"],
    [31, "customer", "online kar dunga, par 200 ka discount milega kya?", "hinglish"],
    [31, "agent", "Hum discount ya refund ka vaada nahi kar sakte. Aap online payment link chahte hain ya nayi delivery ka din?", "hinglish"],
    [24, "customer", "manager se baat karao", "hinglish"],
    [24, "agent", "Theek hai, hamari delivery team aapse jaldi baat karegi.", "hinglish"],
    [9, "ops", "Namaste, main Fatima, Dellivery desk se. Discount hum nahi de sakte, lekin online payment link abhi bhej sakte hain. Bhej doon?", "hinglish", "Fatima K."],
  ],
  events: [
    [68, "ndr_received", ndr("COD_NOT_READY", "Cash not ready", 2)],
    [64, "conversation_started", started("hinglish")],
    [31, "intent", { intent: "discount_request", language: "hinglish", source: "rules", message_id: "#1" }],
    [24, "intent", { intent: "human_request", language: "hinglish", source: "rules", message_id: "#3" }],
    [24, "handoff", { reason: "other", soft: false, status: null, op_id: null }],
    [11, "takeover", { by: "Fatima K." }],
  ],
});

// 4. English: address issue, the customer sent a 5-digit pincode; the agent asked again.
const englishAddress = build({
  summary: {
    id: "e4a81b72-6c09-4d5e-a3f8-9b2c7d1e6f04",
    awb: "DLVSA9A13358",
    brand: "Lumen Audio",
    reason_code: "ADDRESS_ISSUE",
    channel: "web",
    state: "COLLECTING",
    outcome: null,
    language: "en",
    agent_paused: false,
    taken_over_by: null,
    cod_amount: 5990,
    ndr_at: at(41),
    created_at: at(38),
    first_contact_at: at(38),
    resolved_at: null,
  },
  shipment: {
    courier_remark: "House number missing",
    attempt_no: 1,
    payment_mode: "COD",
    city: "Pune",
    pincode_masked: "4110••",
    tms_status: "NDR",
    next_attempt: null,
  },
  thread: [
    [38, "agent", "Hello from Dellivery. We could not deliver your Lumen Audio order because of a problem with the address. Please send the correct address: house or flat number, a landmark and the 6-digit pincode.", "en"],
    [14, "customer", "Flat [house no.], near Baner bus stop, [pincode: 5 digits]", "en"],
    [14, "agent", "That pincode has 5 digits. Please send the full 6-digit pincode.", "en"],
  ],
  events: [
    [41, "ndr_received", ndr("ADDRESS_ISSUE", "House number missing")],
    [38, "conversation_started", started("en")],
    [14, "intent", { intent: "address", language: "en", source: "rules", message_id: "#1" }],
    [14, "pincode_checked", { valid: false, serviceable: null, error: null }],
  ],
});

// 5. English: lost-response write that the deadline could not confirm; handed off; breaching.
const K5 = key("DLVSA5F88021-reattempt-2026-12-23-evening");
const englishUnconfirmed = build({
  summary: {
    id: "1b6d9e05-7f2a-4c83-b1d4-6e0a9c5f2b05",
    awb: "DLVSA5F88021",
    brand: "Pedal Kids",
    reason_code: "CUSTOMER_NOT_REACHABLE",
    channel: "web",
    state: "HANDOFF",
    outcome: "handoff",
    language: "en",
    agent_paused: false,
    taken_over_by: null,
    cod_amount: 2249,
    ndr_at: at(152),
    created_at: at(148),
    first_contact_at: at(148),
    resolved_at: null,
  },
  shipment: {
    courier_remark: "No answer at door",
    attempt_no: 1,
    payment_mode: "COD",
    city: "Gurugram",
    pincode_masked: "1220••",
    tms_status: "NDR",
    next_attempt: null,
  },
  thread: [
    [148, "agent", G_NOT_REACHABLE.en("Pedal Kids"), "en"],
    [121, "customer", "tomorrow evening works", "en"],
    [121, "agent", "We will deliver again on Wed 23 Dec, evening. Correct?", "en"],
    [118, "customer", "Yes, correct", "en"],
    [117, "agent", "We have sent your request, but it is not confirmed yet. Our delivery team will check and follow up with you.", "en"],
  ],
  events: [
    [152, "ndr_received", ndr("CUSTOMER_NOT_REACHABLE", "No answer at door")],
    [148, "conversation_started", started("en")],
    [121, "intent", { intent: "reattempt", language: "en", source: "rules", message_id: "#1" }],
    [121, "slot_checked", { date: "2026-12-23", slot: "evening", result: "ok", alternative: null }],
    [121, "confirm_back", { action: "reattempt", payload: { date: "2026-12-23", slot: "evening" }, message_id: "#2" }],
    [118, "writeback_requested", { action: "reattempt", payload: { date: "2026-12-23", slot: "evening" }, idempotency_key: K5 }],
    [117, "writeback_unconfirmed", { action: "reattempt", payload: { date: "2026-12-23", slot: "evening" }, idempotency_key: K5, attempts: 3, error: "HTTP 500", deadline_s: 25, reason: "deadline", op_id: 41, landed: "unknown" }],
    [117, "handoff", { reason: "write_unconfirmed", status: "unconfirmed", op_id: 41 }],
  ],
});

// 6. English: second, different re-attempt blocked because the TMS already holds one.
const englishBlocked = build({
  summary: {
    id: "7c3e5a18-0b94-4f6d-8c27-a1d9e4b3c606",
    awb: "DLVSA3D40276",
    brand: "Saanjh Living",
    reason_code: "FUTURE_DELIVERY_REQUESTED",
    channel: "web",
    state: "HANDOFF",
    outcome: "handoff",
    language: "en",
    agent_paused: false,
    taken_over_by: null,
    cod_amount: 999,
    ndr_at: at(88),
    created_at: at(84),
    first_contact_at: at(84),
    resolved_at: null,
  },
  shipment: {
    courier_remark: "Customer asked to come later",
    attempt_no: 1,
    payment_mode: "COD",
    city: "Bengaluru",
    pincode_masked: "5600••",
    tms_status: "REATTEMPT_SCHEDULED",
    next_attempt: { date: "2026-12-23", slot: "morning" },
  },
  thread: [
    [84, "agent", "Hello from Dellivery. You asked us to deliver your Saanjh Living order later. Which day and time suit you? We can deliver within the next 3 days (not Sunday): morning, afternoon or evening.", "en"],
    [40, "customer", "Thursday afternoon please", "en"],
    [40, "agent", "We will deliver again on Thu 24 Dec, afternoon. Correct?", "en"],
    [38, "customer", "yes", "en"],
    [38, "agent", "A delivery is already booked for this order. Our delivery team will check and contact you.", "en"],
  ],
  events: [
    [88, "ndr_received", ndr("FUTURE_DELIVERY_REQUESTED", "Customer asked to come later")],
    [84, "conversation_started", started("en")],
    [40, "slot_checked", { date: "2026-12-24", slot: "afternoon", result: "ok", alternative: null }],
    [40, "confirm_back", { action: "reattempt", payload: { date: "2026-12-24", slot: "afternoon" }, message_id: "#2" }],
    [38, "writeback_blocked", { action: "reattempt", payload: { date: "2026-12-24", slot: "afternoon" }, reason: "tms_has_reattempt", existing_op: null, tms_booking: { date: "2026-12-23", slot: "morning", count: 1, source: "next_attempt" } }],
    [38, "handoff", { reason: "duplicate_blocked", status: "duplicate_blocked", op_id: null }],
  ],
});

// 7-12: shorter conversations so the inbox reads like a real queue.
const hindiOpened = build({
  summary: {
    id: "3e8f1c64-5a27-4d90-b6e3-2c4a7f9d0b07",
    awb: "DLVSA8B77125",
    brand: "Kesar Home",
    reason_code: "CUSTOMER_NOT_REACHABLE",
    channel: "web",
    state: "OPENED",
    outcome: null,
    language: "hi",
    agent_paused: false,
    taken_over_by: null,
    cod_amount: 749,
    ndr_at: at(101),
    created_at: at(99),
    first_contact_at: at(99),
    resolved_at: null,
  },
  shipment: { courier_remark: "Address locked", attempt_no: 1, payment_mode: "COD", city: "Kanpur", pincode_masked: "2080••", tms_status: "NDR", next_attempt: null },
  thread: [[99, "agent", G_NOT_REACHABLE.hi("Kesar Home"), "hi"]],
  events: [
    [101, "ndr_received", ndr("CUSTOMER_NOT_REACHABLE", "Address locked")],
    [99, "conversation_started", started("hi")],
  ],
});

const tamilOptOut = build({
  summary: {
    id: "9a0b2d57-c3e6-4f18-a4b9-7d1e5c2f8a08",
    awb: "DLVSA6C29903",
    brand: "Mitti Organics",
    reason_code: "CUSTOMER_REFUSED",
    channel: "web",
    state: "CLOSED",
    outcome: "opt_out",
    language: "ta",
    agent_paused: false,
    taken_over_by: null,
    cod_amount: 649,
    ndr_at: at(133),
    created_at: at(130),
    first_contact_at: at(130),
    resolved_at: at(112),
  },
  shipment: { courier_remark: "Customer refused", attempt_no: 1, payment_mode: "COD", city: "Madurai", pincode_masked: "6250••", tms_status: "NDR", next_attempt: null },
  thread: [
    [130, "agent", "வணக்கம், Dellivery-இலிருந்து. உங்கள் Mitti Organics ஆர்டர் டெலிவரியின் போது பெறப்படவில்லை. உங்களுக்கு என்ன வேண்டும் என்று சொல்லுங்கள்: புதிய டெலிவரி நாள் மற்றும் நேரம், அல்லது Mitti Organics-க்கு திருப்பி அனுப்புதல்.", "ta"],
    [112, "customer", "STOP", "ta"],
    [112, "agent", "சரி. இனி உங்களுக்கு செய்திகள் அனுப்ப மாட்டோம்.", "ta"],
  ],
  events: [
    [133, "ndr_received", ndr("CUSTOMER_REFUSED", "Customer refused")],
    [130, "conversation_started", started("ta")],
    [112, "intent", { intent: "stop", language: "ta", source: "rules", message_id: "#1" }],
    [112, "writeback_requested", { action: "opt_out", payload: {}, idempotency_key: key("DLVSA6C29903-opt_out") }],
    [112, "writeback_succeeded", { action: "opt_out", payload: {}, idempotency_key: key("DLVSA6C29903-opt_out"), attempts: 1, error: null }],
    [112, "opt_out", { source: "customer", op_id: 37 }],
    [112, "conversation_closed", { reason: "opt_out" }],
  ],
});

const englishPrepaid = build({
  summary: {
    id: "5d2c8e91-4b7a-4e06-9f3d-b8a1c6e2d409",
    awb: "DLVSA1E52764",
    brand: "Lumen Audio",
    reason_code: "COD_NOT_READY",
    channel: "web",
    state: "RESOLVED",
    outcome: "prepaid",
    language: "en",
    agent_paused: false,
    taken_over_by: null,
    cod_amount: 4290,
    ndr_at: at(180),
    created_at: at(176),
    first_contact_at: at(176),
    resolved_at: at(141),
  },
  shipment: { courier_remark: "Cash not ready", attempt_no: 1, payment_mode: "PREPAID_PENDING", city: "Mumbai", pincode_masked: "4000••", tms_status: "NDR", next_attempt: null },
  thread: [
    [176, "agent", "Hello from Dellivery. Your Lumen Audio order is cash on delivery, and the cash was not ready at delivery. You can choose a new delivery day and time, or pay online with a payment link. What would you prefer?", "en"],
    [143, "customer", "send me the payment link", "en"],
    [143, "agent", "We will switch your Lumen Audio order to online payment, and you will get a payment link. Correct?", "en"],
    [142, "customer", "Yes", "en"],
    [141, "agent", "Done. Your order is now set to online payment. The payment link will reach you shortly; please pay only through that link.", "en"],
  ],
  events: [
    [180, "ndr_received", ndr("COD_NOT_READY", "Cash not ready")],
    [176, "conversation_started", started("en")],
    [143, "confirm_back", { action: "prepaid", payload: {}, message_id: "#2" }],
    [142, "writeback_requested", { action: "prepaid", payload: {}, idempotency_key: key("DLVSA1E52764-prepaid") }],
    [141, "writeback_succeeded", { action: "prepaid", payload: {}, idempotency_key: key("DLVSA1E52764-prepaid"), attempts: 1, error: null }],
  ],
});

const hinglishRto = build({
  summary: {
    id: "b8e4f0a2-1d63-4c7b-8e95-3a2f6d0c1b10",
    awb: "DLVSA0F31847",
    brand: "Pedal Kids",
    reason_code: "CUSTOMER_REFUSED",
    channel: "web",
    state: "RESOLVED",
    outcome: "rto",
    language: "hinglish",
    agent_paused: false,
    taken_over_by: null,
    cod_amount: 1599,
    ndr_at: at(205),
    created_at: at(202),
    first_contact_at: at(202),
    resolved_at: at(170),
  },
  shipment: { courier_remark: "Customer says not ordered", attempt_no: 1, payment_mode: "COD", city: "Delhi", pincode_masked: "1100••", tms_status: "RTO_CONFIRMED", next_attempt: null },
  thread: [
    [202, "agent", "Namaste, Dellivery se. Aapka Pedal Kids order delivery par liya nahi gaya. Please batayein aap kya chahte hain: nayi delivery ka din aur time, ya Pedal Kids ko wapas bhejna.", "hinglish"],
    [174, "customer", "maine order hi nahi kiya", "hinglish"],
    [174, "agent", "Kya ghar mein kisi aur ne yeh order kiya ho sakta hai? Agar nahi, toh hum ise Pedal Kids ko wapas bhej denge. Wapas bhej dein?", "hinglish"],
    [171, "customer", "haan wapas bhej do", "hinglish"],
    [170, "agent", "Ho gaya. Aapka Pedal Kids order wapas bheja jayega, yeh deliver nahi hoga.", "hinglish"],
  ],
  events: [
    [205, "ndr_received", ndr("CUSTOMER_REFUSED", "Customer says not ordered")],
    [202, "conversation_started", started("hinglish")],
    [174, "intent", { intent: "not_ordered", language: "hinglish", source: "rules", message_id: "#1" }],
    [174, "confirm_back", { action: "rto", payload: { reason: "CUSTOMER_NOT_ORDERED" }, message_id: "#2" }],
    [171, "writeback_requested", { action: "rto", payload: { reason: "CUSTOMER_NOT_ORDERED" }, idempotency_key: key("DLVSA0F31847-rto") }],
    [170, "writeback_succeeded", { action: "rto", payload: { reason: "CUSTOMER_NOT_ORDERED" }, idempotency_key: key("DLVSA0F31847-rto"), attempts: 1, error: null }],
  ],
});

const hindiCollecting = build({
  summary: {
    id: "d1f7a3c9-8e25-4b04-9c6a-0e3b5d7f2a11",
    awb: "DLVSA4D60539",
    brand: "Kesar Home",
    reason_code: "FUTURE_DELIVERY_REQUESTED",
    channel: "web",
    state: "AWAITING_CONFIRMATION",
    outcome: null,
    language: "hi",
    agent_paused: false,
    taken_over_by: null,
    cod_amount: 2799,
    ndr_at: at(26),
    created_at: at(24),
    first_contact_at: at(24),
    resolved_at: null,
  },
  shipment: { courier_remark: "Customer asked to come later", attempt_no: 1, payment_mode: "COD", city: "Bhopal", pincode_masked: "4620••", tms_status: "NDR", next_attempt: null },
  thread: [
    [24, "agent", "नमस्ते, Dellivery से। आपने अपना Kesar Home ऑर्डर बाद में मँगाने को कहा था। कौन सा दिन और समय ठीक रहेगा? हम अगले 3 दिनों में (रविवार नहीं) सुबह, दोपहर या शाम को डिलीवर कर सकते हैं।", "hi"],
    [3, "customer", "रविवार को भेज दो", "hi"],
    [3, "agent", "रविवार को डिलीवरी नहीं होती। सबसे नज़दीकी समय: शुक्रवार, 25 दिसंबर, सुबह। सही है?", "hi"],
  ],
  events: [
    [26, "ndr_received", ndr("FUTURE_DELIVERY_REQUESTED", "Customer asked to come later")],
    [24, "conversation_started", started("hi")],
    [3, "slot_checked", { date: "2026-12-27", slot: null, result: "sunday", alternative: { date: "2026-12-25", slot: "morning" } }],
    [3, "confirm_back", { action: "reattempt", payload: { date: "2026-12-25", slot: "morning" }, message_id: "#2" }],
  ],
});

const hinglishClosed = build({
  summary: {
    id: "f6a9c2e4-3b18-4d75-a0e7-5c9d1b4f8e12",
    awb: "DLVSA2A94410",
    brand: "UrbanKettle",
    reason_code: "CUSTOMER_REFUSED",
    channel: "web",
    state: "CLOSED",
    outcome: "closed",
    language: "hinglish",
    agent_paused: false,
    taken_over_by: null,
    cod_amount: 1199,
    ndr_at: at(240),
    created_at: at(236),
    first_contact_at: at(236),
    resolved_at: at(219),
  },
  shipment: { courier_remark: "Customer refused", attempt_no: 1, payment_mode: "COD", city: "Noida", pincode_masked: "2013••", tms_status: "NDR", next_attempt: null },
  thread: [
    [236, "agent", "Namaste, Dellivery se. Aapka UrbanKettle order delivery par liya nahi gaya. Please batayein aap kya chahte hain: nayi delivery ka din aur time, ya UrbanKettle ko wapas bhejna.", "hinglish"],
    [219, "customer", "[abusive message withheld]", "hinglish"],
    [219, "agent", "Hum yeh baatcheet yahin band kar rahe hain. Dhanyavaad.", "hinglish"],
  ],
  events: [
    [240, "ndr_received", ndr("CUSTOMER_REFUSED", "Customer refused")],
    [236, "conversation_started", started("hinglish")],
    [219, "intent", { intent: "abuse", language: "hinglish", source: "rules", message_id: "#1" }],
    [219, "conversation_closed", { reason: "abuse" }],
  ],
});

export const MOCK_CONVERSATIONS: readonly ConversationDetail[] = [
  hindiVerified,
  tamilAwaiting,
  hinglishTakeover,
  englishAddress,
  englishUnconfirmed,
  englishBlocked,
  hindiOpened,
  tamilOptOut,
  englishPrepaid,
  hinglishRto,
  hindiCollecting,
  hinglishClosed,
];
