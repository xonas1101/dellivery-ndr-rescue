import { describe, expect, it } from "vitest";
import { MOCK_CONVERSATIONS, MOCK_NOW } from "../mock/data";
import { needsHuman } from "../sla";
import { LANGUAGES, MESSAGE_ROLES, OUTCOMES, STATES, TIMELINE_EVENT_TYPES, type TimelineEventType } from "../types";
import { ApiError } from "./client";
import { MockConsoleApi } from "./mock";

// Required detail keys per CONTRACTS v1.3.1 C3.5 (subset the console reads).
const REQUIRED: Partial<Record<TimelineEventType, string[]>> = {
  ndr_received: ["ndr_id", "reason_code", "courier_remark", "attempt_no", "source"],
  conversation_started: ["channel", "language", "opted_out"],
  intent: ["intent", "language", "source", "message_id"],
  slot_checked: ["date", "slot", "result", "alternative"],
  pincode_checked: ["valid", "serviceable", "error"],
  confirm_back: ["action", "payload", "message_id"],
  writeback_requested: ["action", "payload", "idempotency_key"],
  writeback_succeeded: ["action", "payload", "idempotency_key", "attempts", "error"],
  writeback_verified: ["action", "payload", "idempotency_key", "attempts", "error"],
  writeback_unconfirmed: ["action", "payload", "idempotency_key", "attempts", "error", "deadline_s", "reason", "op_id", "landed"],
  writeback_blocked: ["action", "payload", "reason", "existing_op"],
  handoff: ["reason"],
  opt_out: ["source", "op_id"],
  conversation_closed: ["reason"],
  takeover: ["by"],
};

describe("mock fixtures follow the C3 vocabulary", () => {
  it("uses only contract states, outcomes, languages, roles and event types", () => {
    for (const c of MOCK_CONVERSATIONS) {
      expect(STATES).toContain(c.summary.state);
      if (c.summary.outcome) expect(OUTCOMES).toContain(c.summary.outcome);
      expect(LANGUAGES).toContain(c.summary.language);
      for (const m of c.messages) expect(MESSAGE_ROLES).toContain(m.role);
      for (const e of c.events) expect(TIMELINE_EVENT_TYPES).toContain(e.type);
    }
  });
  it("carries the required detail keys for each event type", () => {
    for (const c of MOCK_CONVERSATIONS)
      for (const e of c.events)
        for (const k of REQUIRED[e.type] ?? []) expect(e.detail, `${c.summary.awb} ${e.type}.${k}`).toHaveProperty(k);
  });
  it("covers all four languages, including Devanagari and Tamil script", () => {
    const langs = new Set(MOCK_CONVERSATIONS.map((c) => c.summary.language));
    expect([...langs].sort()).toEqual(["en", "hi", "hinglish", "ta"]);
    const text = MOCK_CONVERSATIONS.flatMap((c) => c.messages.map((m) => m.text)).join(" ");
    expect(text).toMatch(/[\u0900-\u097F]/);
    expect(text).toMatch(/[\u0B80-\u0BFF]/);
  });
  it("contains no 10-digit phone numbers and no API keys", () => {
    const blob = JSON.stringify(MOCK_CONVERSATIONS);
    expect(blob).not.toMatch(/\b[6-9]\d{9}\b/);
    expect(blob).not.toMatch(/tms_api_key/);
  });
  it("an action outcome only appears with a succeeded or verified write (C3.2)", () => {
    for (const c of MOCK_CONVERSATIONS) {
      if (["reattempt", "address_update", "prepaid", "rto"].includes(c.summary.outcome ?? "")) {
        expect(c.events.some((e) => e.type === "writeback_succeeded" || e.type === "writeback_verified"), c.summary.awb).toBe(true);
      }
    }
  });
});

describe("MockConsoleApi", () => {
  const api = new MockConsoleApi();

  it("puts conversations that need a human at the top of the queue", async () => {
    const list = await api.listConversations();
    expect(list).toHaveLength(MOCK_CONVERSATIONS.length);
    const firstNonHuman = list.findIndex((c) => !needsHuman(c));
    expect(list.slice(firstNonHuman).some(needsHuman)).toBe(false);
  });
  it("filters by state group, language and SLA breach", async () => {
    expect((await api.listConversations({ state: "needs_human" })).every(needsHuman)).toBe(true);
    expect((await api.listConversations({ language: "ta" })).map((c) => c.language)).toEqual(["ta", "ta"]);
    const breaching = await api.listConversations({ slaBreach: true });
    expect(breaching.map((c) => c.awb)).toContain("DLVSA5F88021");
  });
  it("returns null for an unknown id and the detail for a known one", async () => {
    expect(await api.getConversation("nope")).toBeNull();
    const d = await api.getConversation(MOCK_CONVERSATIONS[0]!.summary.id);
    expect(d?.summary.awb).toBe("DLVSA4B21907");
  });
  it("uses the frozen clock", () => {
    expect(api.now()).toBe(MOCK_NOW);
  });
  it("raises ApiError when failing, for error states", async () => {
    await expect(new MockConsoleApi({ fail: true }).listConversations()).rejects.toBeInstanceOf(ApiError);
  });
});
