import { describe, expect, it } from "vitest";
import { MOCK_CONVERSATIONS, MOCK_NOW } from "../mock/data";
import { LANGUAGES, MESSAGE_ROLES, OUTCOMES, STATES, TIMELINE_CATEGORIES, TIMELINE_EVENT_TYPES, type TimelineEventType } from "../types";
import { ApiError } from "./client";
import { C6_3_INBOX, C6_4_DETAIL } from "./fixtures";
import { MockConsoleApi, slaDue, sortInbox, toItem } from "./mock";
import { consoleHref, resolveMode } from "./index";

// Required detail keys per CONTRACTS v2.2 C3.5 (subset the console reads).
const REQUIRED: Partial<Record<TimelineEventType, string[]>> = {
  ndr_received: ["ndr_id", "reason_code", "courier_remark", "attempt_no", "source"],
  auto_start: ["ndr_id", "result", "conversation_id"],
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
  retry_hook_failed: ["op_id", "error_id"],
  handoff: ["reason"],
  opt_out: ["source", "op_id"],
  conversation_closed: ["reason"],
  takeover: ["by"],
};

const sortedKeys = (o: object) => Object.keys(o).sort();

describe("mock records have exactly the C6 shapes", () => {
  it("inbox items carry exactly the C6.3 item keys", () => {
    const want = sortedKeys(C6_3_INBOX.items[0]!);
    for (const r of MOCK_CONVERSATIONS) expect(sortedKeys(toItem(r.detail)), r.detail.awb).toEqual(want);
  });
  it("details carry exactly the C6.4 keys, shipment and ops included", () => {
    for (const r of MOCK_CONVERSATIONS) {
      expect(sortedKeys(r.detail), r.detail.awb).toEqual(sortedKeys(C6_4_DETAIL));
      expect(sortedKeys(r.detail.shipment)).toEqual(sortedKeys(C6_4_DETAIL.shipment));
      for (const op of r.detail.ops) expect(sortedKeys(op)).toEqual(sortedKeys(C6_4_DETAIL.ops[0]!));
    }
  });
  it("uses only contract states, outcomes, languages, roles, event types and categories", () => {
    for (const r of MOCK_CONVERSATIONS) {
      expect(STATES).toContain(r.detail.state);
      if (r.detail.outcome) expect(OUTCOMES).toContain(r.detail.outcome);
      expect(LANGUAGES).toContain(r.detail.language);
      for (const m of r.messages) expect(MESSAGE_ROLES).toContain(m.role);
      for (const e of r.timeline) {
        expect(TIMELINE_EVENT_TYPES).toContain(e.type);
        expect(TIMELINE_CATEGORIES).toContain(e.category);
      }
    }
  });
  it("carries the required detail keys for each event type", () => {
    for (const r of MOCK_CONVERSATIONS)
      for (const e of r.timeline)
        for (const k of REQUIRED[e.type as TimelineEventType] ?? []) expect(e.detail, `${r.detail.awb} ${e.type}.${k}`).toHaveProperty(k);
  });
  it("covers all four languages, including Devanagari and Tamil script", () => {
    expect([...new Set(MOCK_CONVERSATIONS.map((r) => r.detail.language))].sort()).toEqual(["en", "hi", "hinglish", "ta"]);
    const text = MOCK_CONVERSATIONS.flatMap((r) => r.messages.map((m) => m.text)).join(" ");
    expect(text).toMatch(/[\u0900-\u097F]/);
    expect(text).toMatch(/[\u0B80-\u0BFF]/);
  });
  it("is masked like the server: no 10-digit phone, no full pincode, no API key", () => {
    const blob = JSON.stringify(MOCK_CONVERSATIONS);
    expect(blob).not.toMatch(/\b[6-9]\d{9}\b/);
    expect(blob).not.toMatch(/tms_api_key/);
    for (const r of MOCK_CONVERSATIONS) {
      expect(r.detail.shipment.address.pincode ?? "").toMatch(/^(\d{3}\*\*\*)?$/);
      expect(r.detail.shipment.customer.phone).toMatch(/^••••••\d{4}$/);
    }
  });
  it("an action outcome only appears with a succeeded or verified write (C3.2)", () => {
    for (const r of MOCK_CONVERSATIONS) {
      if (["reattempt", "address_update", "prepaid", "rto"].includes(r.detail.outcome ?? "")) {
        expect(r.timeline.some((e) => e.type === "writeback_succeeded" || e.type === "writeback_verified"), r.detail.awb).toBe(true);
      }
    }
  });
  it("cost at risk is COD + 175 while unresolved, else 0 (C6.3.1)", () => {
    for (const r of MOCK_CONVERSATIONS) {
      const unresolved = [null, "handoff", "no_reply"].includes(r.detail.outcome);
      expect(r.detail.cod_and_rto_cost_at_risk_inr).toBe(unresolved ? (r.detail.cod_amount ?? 0) + 175 : 0);
    }
  });
});

describe("MockConsoleApi (C6.3 semantics)", () => {
  const api = new MockConsoleApi();

  it("pages, totals and counts", async () => {
    const p = await api.listConversations({ per_page: 5 });
    expect(p.items).toHaveLength(5);
    expect(p.total).toBe(MOCK_CONVERSATIONS.length);
    expect(p.next_page).toBe(2);
    const last = await api.listConversations({ per_page: 5, page: 3 });
    expect(last.next_page).toBeNull();
    expect(p.counts.needs_human).toBe(MOCK_CONVERSATIONS.filter((r) => r.detail.needs_human).length);
    expect(p.cursor).toMatch(/^m\d+-e\d+$/);
  });
  it("filters by needs_human, language, state, channel, awb prefix and SLA breach", async () => {
    expect((await api.listConversations({ needs_human: true })).items.every((c) => c.state === "HANDOFF" && !c.agent_paused)).toBe(true);
    expect((await api.listConversations({ language: ["ta"] })).items.map((c) => c.language)).toEqual(["ta", "ta"]);
    expect((await api.listConversations({ state: ["RESOLVED"] })).items.every((c) => c.state === "RESOLVED")).toBe(true);
    expect((await api.listConversations({ channel: ["eval"] })).items.map((c) => c.awb)).toEqual(["DLVEV0042118"]);
    expect((await api.listConversations({ awb: "DLVSA5" })).items.map((c) => c.awb)).toEqual(["DLVSA5F88021"]);
    expect((await api.listConversations({ sla_breach: true })).items.map((c) => c.awb)).toContain("DLVSA5F88021");
  });
  it("counts ignore every filter except channel and tenant", async () => {
    const all = await api.listConversations();
    const filtered = await api.listConversations({ language: ["ta"] });
    expect(filtered.counts).toEqual(all.counts);
  });
  it("sorts by cost at risk, ties by id", async () => {
    const p = await api.listConversations({ sort: "cod_and_rto_cost_at_risk_inr", order: "desc" });
    const v = p.items.map((c) => c.cod_and_rto_cost_at_risk_inr);
    expect(v).toEqual([...v].sort((a, b) => b - a));
  });
  it("sla_due puts conversations without a pending SLA last", () => {
    const items = MOCK_CONVERSATIONS.map((r) => toItem(r.detail));
    const sorted = sortInbox(items, "sla_due", "asc");
    const firstNull = sorted.findIndex((c) => slaDue(c) == null);
    expect(firstNull).toBeGreaterThan(0);
    expect(sorted.slice(firstNull).every((c) => slaDue(c) == null)).toBe(true);
  });
  it("404s an unknown id with conversation_not_found", async () => {
    await expect(api.getConversation("nope")).rejects.toMatchObject({ status: 404, code: "conversation_not_found" });
    const d = await api.getConversation(MOCK_CONVERSATIONS[0]!.detail.id);
    expect(d.awb).toBe("DLVSA6B30715");
  });
  it("is read-only and has no stream", async () => {
    await expect(api.takeover()).rejects.toBeInstanceOf(ApiError);
    expect(api.streamUrl()).toBeNull();
    expect(api.now()).toBe(MOCK_NOW);
  });
  it("raises ApiError when failing, for error states", async () => {
    await expect(new MockConsoleApi({ fail: true }).listConversations()).rejects.toBeInstanceOf(ApiError);
  });
});

describe("client selection", () => {
  it("defaults to the real API; ?mock=1 or the build flag picks sample data", () => {
    expect(resolveMode(undefined, "")).toBe("http");
    expect(resolveMode(undefined, "?c=abc")).toBe("http");
    expect(resolveMode(undefined, "?mock=1&c=abc")).toBe("mock");
    expect(resolveMode("mock", "")).toBe("mock");
    expect(resolveMode("http", "?mock=0")).toBe("http");
  });
  it("console links carry only the conversation id and the mock flag", () => {
    expect(consoleHref("6f1c", "http")).toBe("/console/?c=6f1c");
    expect(consoleHref("6f1c", "mock")).toBe("/console/?c=6f1c&mock=1");
    expect(consoleHref(null, "http")).toBe("/console/");
  });
});
