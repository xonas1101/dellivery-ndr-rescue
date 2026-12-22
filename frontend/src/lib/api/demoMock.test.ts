import { describe, expect, it } from "vitest";
import { buildTrace, chaosNote } from "../trace";
import { ApiError } from "./client";
import { DemoBudget, MockDemoApi, mockMask, mockSlotOptions } from "./demoMock";
import { MockConsoleApi } from "./mock";

function setup(opts: { random?: () => number; remindAvailable?: boolean } = {}) {
  let wall = 1_000_000;
  const console = new MockConsoleApi();
  const demo = new MockDemoApi(console, { wallNow: () => wall, ...opts });
  return { console, demo, advance: (ms: number) => (wall += ms) };
}

const fail = (p: Promise<unknown>) => p.then(() => null, (e: unknown) => e as ApiError);

describe("DemoBudget (mock of the server's pacing)", () => {
  it("enforces the create interval with Retry-After", () => {
    const b = new DemoBudget(12, 20);
    expect(b.reserve(2, 0, true)).toBeNull();
    expect(b.reserve(2, 5_000, true)).toBe(15);
    expect(b.reserve(2, 20_000, true)).toBeNull();
  });
  it("enforces the rolling budget and names when it fits", () => {
    const b = new DemoBudget(12, 20);
    expect(b.reserve(4, 0)).toBeNull();
    expect(b.reserve(4, 10_000)).toBeNull();
    expect(b.reserve(4, 20_000)).toBeNull();
    expect(b.reserve(4, 30_000)).toBe(30);
    expect(b.reserve(4, 60_000)).toBeNull();
  });
});

describe("MockDemoApi simulates C8", () => {
  it("create returns the C8.2 shape and the conversation appears in the mock console", async () => {
    const { console, demo } = setup();
    const res = await demo.createNdr({ reason_code: "CUSTOMER_NOT_REACHABLE", language: "ta" });
    expect(Object.keys(res).sort()).toEqual(["awb", "conversation_id", "language", "messages"]);
    expect(res.language).toBe("ta");
    expect(res.messages[0]!.role).toBe("agent");
    expect(res.messages[0]!.delivered).toBe(true);
    const detail = await console.getConversation(res.conversation_id);
    expect(detail.channel).toBe("web");
    const tl = await console.getTimeline(res.conversation_id);
    expect(tl.items.find((e) => e.type === "ndr_received")?.detail.source).toBe("demo");
  });

  it("validates the create body (422) and paces creates (429 with Retry-After)", async () => {
    const { demo, advance } = setup();
    expect((await fail(demo.createNdr({ reason_code: "NOPE", language: "en" })))?.code).toBe("invalid_request");
    expect((await fail(demo.createNdr({ reason_code: "ADDRESS_ISSUE", language: "en", customer_name: "R2D2" })))?.code).toBe("invalid_request");
    await demo.createNdr({ reason_code: "ADDRESS_ISSUE", language: "en", customer_name: "Asha" });
    advance(4_000);
    const e = await fail(demo.createNdr({ reason_code: "ADDRESS_ISSUE", language: "en" }));
    expect(e?.status).toBe(429);
    expect(e?.code).toBe("demo_rate_limited");
    expect(e?.retryAfter).toBe(16);
  });

  it("a chip turn gets a confirm-back; yes books once and the trace shows succeeded", async () => {
    const { console, demo } = setup({ random: () => 0.9 });
    const { conversation_id: id } = await demo.createNdr({ reason_code: "CUSTOMER_NOT_REACHABLE", language: "hi" });
    const { options } = await demo.getSlotOptions(id);
    expect(options.length).toBeGreaterThan(0);
    const r1 = await demo.playTurn(id, { text: options[0]!.text });
    expect(r1.messages[0]!.text).toContain(options[0]!.label);
    expect(r1.messages[0]!.text).toContain("सही है?");
    await demo.playTurn(id, { text: "हाँ" });
    const d = await console.getConversation(id);
    expect(d.state).toBe("RESOLVED");
    expect(d.ops).toHaveLength(1);
    expect(d.ops[0]!.status).toBe("succeeded");
    const types = (await console.getTimeline(id)).items.map((e) => e.type);
    expect(types).toContain("confirm_back");
    expect(types.filter((t) => t.startsWith("writeback_"))).toEqual(["writeback_requested", "writeback_succeeded"]);
  });

  it("chaos at 1.0 drops the response and recovers with the same key, one booking", async () => {
    for (const second of [0.1, 0.9]) {
      const draws = [0, second];
      const { console, demo } = setup({ random: () => draws.shift() ?? 0.5 });
      expect(await demo.setChaos(1)).toEqual({ lost_response_rate: 1, scope: "demo_conversations" });
      const { conversation_id: id } = await demo.createNdr({ reason_code: "CUSTOMER_NOT_REACHABLE", language: "en" });
      const { options } = await demo.getSlotOptions(id);
      await demo.playTurn(id, { text: options[1]!.text });
      await demo.playTurn(id, { text: "yes" });
      const d = await console.getConversation(id);
      const tl = (await console.getTimeline(id)).items;
      const chain = buildTrace(tl, d.ops).find((x) => x.kind === "chain");
      expect(chain?.kind).toBe("chain");
      if (chain?.kind !== "chain") continue;
      expect(chain.chain.chaos).toBe(true);
      expect(chain.chain.status).toBe("done");
      expect(d.ops).toHaveLength(1);
      const final = tl.find((e) => e.type === "writeback_verified" || e.type === "writeback_succeeded")!;
      expect(final.detail.chaos_lost_response).toBe(true);
      if (final.type === "writeback_succeeded") expect(final.detail.replayed).toBe(true);
      expect(chaosNote(chain.chain)).toMatch(/one booking/);
    }
  });

  it("chaos rejects values outside 0..1 and non-numbers (422)", async () => {
    const { demo } = setup();
    expect((await fail(demo.setChaos(1.5)))?.code).toBe("invalid_request");
    expect((await fail(demo.setChaos(Number.NaN)))?.code).toBe("invalid_request");
    expect((await fail(demo.setChaos(true as unknown as number)))?.code).toBe("invalid_request");
  });

  it("only demo conversations can be driven (404 for sample and eval ones)", async () => {
    const { console, demo } = setup();
    const page = await console.listConversations({ per_page: 100 });
    const notDemo = [];
    for (const c of page.items) {
      const tl = await console.getTimeline(c.id);
      const ndr = tl.items.find((e) => e.type === "ndr_received");
      if (c.channel !== "web" || ndr?.detail.source !== "demo") notDemo.push(c);
    }
    expect(notDemo.some((c) => c.channel === "eval")).toBe(true);
    expect(notDemo.some((c) => c.channel === "web")).toBe(true);
    for (const c of notDemo) {
      expect((await fail(demo.playTurn(c.id, { text: "hi" })))?.code).toBe("conversation_not_found");
      expect((await fail(demo.remind(c.id)))?.code).toBe("conversation_not_found");
    }
  });

  it("remind sends once, then 409 reminder_already_sent", async () => {
    const { console, demo } = setup();
    const { conversation_id: id } = await demo.createNdr({ reason_code: "CUSTOMER_NOT_REACHABLE", language: "hinglish" });
    const r = await demo.remind(id);
    expect(r.messages).toHaveLength(1);
    expect(r.messages[0]!.role).toBe("agent");
    expect(r.reminder_sent_at).toBe(r.messages[0]!.created_at);
    expect((await console.getConversation(id)).reminder_sent_at).toBe(r.reminder_sent_at);
    expect((await console.getTimeline(id)).items.some((e) => e.type === "reminder")).toBe(true);
    expect((await fail(demo.remind(id)))?.code).toBe("reminder_already_sent");
  });

  it("remind is 501 not_available without remind_now", async () => {
    const { demo } = setup({ remindAvailable: false });
    const { conversation_id: id } = await demo.createNdr({ reason_code: "CUSTOMER_NOT_REACHABLE", language: "en" });
    const e = await fail(demo.remind(id));
    expect(e?.status).toBe(501);
    expect(e?.code).toBe("not_available");
  });

  it("remind is 409 reminder_not_sent when the customer spoke last (here: under a takeover)", async () => {
    const { console, demo } = setup();
    const { conversation_id: id } = await demo.createNdr({ reason_code: "CUSTOMER_NOT_REACHABLE", language: "en" });
    await console.takeover(id);
    await demo.playTurn(id, { text: "anyone there?" });
    expect((await fail(demo.remind(id)))?.code).toBe("reminder_not_sent");
  });

  it("remind on a resolved conversation is reminder_not_sent", async () => {
    const { demo } = setup({ random: () => 0.9 });
    const { conversation_id: id } = await demo.createNdr({ reason_code: "CUSTOMER_NOT_REACHABLE", language: "en" });
    const { options } = await demo.getSlotOptions(id);
    await demo.playTurn(id, { text: options[0]!.text });
    await demo.playTurn(id, { text: "yes" });
    expect((await fail(demo.remind(id)))?.code).toBe("reminder_not_sent");
  });

  it("while taken over the agent does not reply (empty list)", async () => {
    const { console, demo } = setup();
    const { conversation_id: id } = await demo.createNdr({ reason_code: "CUSTOMER_NOT_REACHABLE", language: "en" });
    await console.takeover(id);
    expect(await demo.playTurn(id, { text: "hello" })).toEqual({ messages: [] });
  });

  it("masks phone numbers and pincodes in stored customer text, as the server would", async () => {
    expect(mockMask("call 9876543210 at 560001")).toBe("call [PHONE_1] at [PIN_1]");
  });

  it("slot option labels read like format_date_slot and skip Sundays", () => {
    const opts = mockSlotOptions(Date.parse("2026-12-25T10:00:00Z"), "en");
    expect(opts.some((o) => o.date === "2026-12-27")).toBe(false);
    expect(opts[0]).toEqual({ date: "2026-12-26", slot: "morning", label: "Sat 26 Dec, morning", text: "Sat 26 Dec, morning" });
  });
});
