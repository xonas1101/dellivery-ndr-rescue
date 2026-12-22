// Verbatim examples from docs/CONTRACTS.md v2.5 C8 (F-04). Each constant names its source.
// Do not edit these to suit the UI: if the contract changes, copy the new example here.

import type {
  ChaosResponse,
  DemoConfig,
  DemoCreateResponse,
  DemoTurnResponse,
  RemindResponse,
  SlotOptionsResponse,
} from "../types";

/** C8.1 `GET /api/demo/config`. */
export const C8_1_CONFIG: DemoConfig = {
  enabled: true,
  reason_codes: ["CUSTOMER_NOT_REACHABLE", "ADDRESS_ISSUE", "FUTURE_DELIVERY_REQUESTED", "CUSTOMER_REFUSED", "COD_NOT_READY"],
  languages: ["en", "hi", "hinglish", "ta"],
  min_interval_s: 20,
  budget_per_min: 12,
  chaos: { lost_response_rate: 0.0 },
};

/** C8.2 "Response 201". */
export const C8_2_CREATE: DemoCreateResponse = {
  conversation_id: "0b7e9d4c-2a1f-4c3e-9d8b-7a6f5e4d3c2b",
  awb: "DLVSAMPLE100777",
  language: "hi",
  messages: [
    {
      id: 501,
      role: "agent",
      text: "नमस्ते! आपका ऑर्डर डिलीवर नहीं हो पाया। हम दोबारा कब आएं?",
      language: "hi",
      created_at: "2026-12-23T05:00:01Z",
      author: null,
      delivered: true,
    },
  ],
};

/** C8.3 "Response 200". */
export const C8_3_TURN: DemoTurnResponse = {
  messages: [
    { id: 503, role: "agent", text: "गुरु, 24 दिसंबर, सुबह। सही है?", language: "hi", created_at: "2026-12-23T05:00:40Z", author: null, delivered: true },
  ],
};

/** C8.4 response. */
export const C8_4_SLOTS: SlotOptionsResponse = {
  language: "hi",
  options: [
    { date: "2026-12-24", slot: "morning", label: "गुरु, 24 दिसंबर, सुबह", text: "गुरु, 24 दिसंबर, सुबह" },
    { date: "2026-12-24", slot: "afternoon", label: "गुरु, 24 दिसंबर, दोपहर", text: "गुरु, 24 दिसंबर, दोपहर" },
  ],
};

/** C8.5 response (GET and POST). */
export const C8_5_CHAOS: ChaosResponse = { lost_response_rate: 0.5, scope: "demo_conversations" };

/** C8.6 "Response 200". */
export const C8_6_REMIND: RemindResponse = {
  messages: [
    {
      id: 512,
      role: "agent",
      text: "Reminder: we can deliver your order between Thu 24 Dec and Sat 26 Dec. Which day suits you?",
      language: "en",
      created_at: "2026-12-23T05:10:00Z",
      author: null,
      delivered: true,
    },
  ],
  reminder_sent_at: "2026-12-23T05:10:00Z",
};
