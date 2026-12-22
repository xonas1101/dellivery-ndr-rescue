import { describe, expect, it } from "vitest";
import { C6_4_DETAIL, C6_5_MESSAGES, C6_6_TIMELINE } from "./api/fixtures";
import { buildTrace, categoryOf, chaosNote, describeEvent, isConfirmedWrite, mergeThread, payloadSummary, type WriteChain } from "./trace";
import { TIMELINE_EVENT_TYPES, type TimelineItem } from "./types";

let seq = 0;
const ev = (type: string, detail: Record<string, unknown> = {}, at = "2026-12-22T10:00:00Z"): TimelineItem => ({
  id: ++seq,
  type,
  category: categoryOf(type),
  conversation_id: "c",
  created_at: at,
  detail,
});

describe("never shows an action as done unless succeeded/verified", () => {
  it("only two event types are confirmed writes", () => {
    expect(TIMELINE_EVENT_TYPES.filter(isConfirmedWrite)).toEqual(["writeback_succeeded", "writeback_verified"]);
  });
  it("every other type renders with a non-done tone", () => {
    for (const t of TIMELINE_EVENT_TYPES) {
      const tone = describeEvent(ev(t, { action: "reattempt" })).tone;
      expect(tone === "done", t).toBe(isConfirmedWrite(t));
    }
  });
  it("unconfirmed and failed read as not confirmed yet", () => {
    expect(describeEvent(ev("writeback_unconfirmed", { action: "reattempt" })).title).toBe("Re-attempt not confirmed yet");
    expect(describeEvent(ev("writeback_failed", { action: "reattempt" })).title).toBe("Re-attempt not confirmed yet");
  });
});

describe("categories follow the C6.6 table", () => {
  it("maps the v2.1/v2.2 additions", () => {
    expect(categoryOf("auto_start")).toBe("ingest");
    expect(categoryOf("retry_hook_failed")).toBe("retry");
    expect(categoryOf("hand_back_applied")).toBe("ops");
    expect(categoryOf("write_not_sent")).toBe("writeback");
    expect(categoryOf("writeback_whatever_new")).toBe("writeback");
    expect(categoryOf("brand_new_type")).toBe("other");
  });
  it("agrees with the server's category on every row of the C6.6 example", () => {
    for (const e of C6_6_TIMELINE.items) expect(categoryOf(e.type), e.type).toBe(e.category);
  });
});

describe("event descriptions", () => {
  it("auto_start shows its result", () => {
    expect(describeEvent(ev("auto_start", { ndr_id: "N", result: "started", conversation_id: "x", messages: 1 })).title).toBe("Auto-start: Greeted the customer");
    const skipped = describeEvent(ev("auto_start", { ndr_id: "N", result: "not_open", conversation_id: null, tms_status: "REATTEMPT_SCHEDULED" }));
    expect(skipped).toMatchObject({ tone: "blocked", toneWord: "Skipped" });
    expect(skipped.fields).toContainEqual({ label: "TMS status", value: "REATTEMPT_SCHEDULED", code: true });
  });
  it("retry_hook_failed reads as conversation not updated", () => {
    const s = describeEvent(ev("retry_hook_failed", { op_id: 17, error_id: "abcdef012345" }));
    expect(s.title).toBe("Conversation not updated");
    expect(s.tone).toBe("failed");
  });
  it("shows the conflicting TMS booking on a block", () => {
    const s = describeEvent(ev("writeback_blocked", { action: "reattempt", reason: "tms_has_reattempt", existing_op: null, tms_booking: { date: "2026-12-23", slot: "morning", count: 1, source: "next_attempt" } }));
    expect(s.tone).toBe("blocked");
    expect(s.fields).toContainEqual({ label: "In TMS", value: "Wed 23 Dec, morning" });
    expect(s.fields).toContainEqual({ label: "Why", value: "tms has reattempt" });
  });
  it("never prints an address line, only city and the cut pincode", () => {
    expect(payloadSummary("address", { line1: "[HOUSE_1], [ADDR_1]", city: "Pune", pincode: "411***" })).toBe("Pune 411***");
  });
  it("labels a refused slot as refused", () => {
    expect(describeEvent(ev("slot_checked", { date: "2026-12-27", slot: "morning", result: "sunday", alternative: { date: "2026-12-28", slot: "morning" } }))).toMatchObject({ tone: "blocked", toneWord: "Refused", title: "Slot refused: sunday" });
  });
  it("ignores unknown detail keys and survives missing ones", () => {
    expect(() => describeEvent(ev("writeback_failed", { surprise: { nested: true } }))).not.toThrow();
    expect(describeEvent(ev("takeover", {})).title).toBe("Taken over by ops");
    expect(describeEvent(ev("totally_new_event")).title).toBe("totally new event");
  });
});

describe("buildTrace groups write-back events by idempotency key", () => {
  it("folds the C6.6 example into one chain that ends written, resumed by the retry job", () => {
    const entries = buildTrace(C6_6_TIMELINE.items, C6_4_DETAIL.ops);
    const chains = entries.filter((x) => x.kind === "chain");
    expect(chains).toHaveLength(1);
    const c = (chains[0] as { chain: WriteChain }).chain;
    expect(c.steps.map((s) => s.label)).toEqual(["Requested", "Not confirmed", "Written"]);
    expect(c).toMatchObject({ status: "done", statusWord: "Written to TMS", attempts: 3, replayed: true, viaRetry: true, opId: 17, landed: null });
    expect(c.key).toBe(C6_4_DETAIL.ops[0]!.idempotency_key);
    // The chain sits where its first event was: after confirm_back (335), before handoff (338).
    const order = entries.map((x) => (x.kind === "chain" ? "chain" : x.event.type));
    expect(order).toEqual(["ndr_received", "conversation_started", "intent", "slot_checked", "confirm_back", "chain", "handoff"]);
  });
  it("an unconfirmed chain stays not confirmed, with landed shown", () => {
    const [x] = buildTrace([
      ev("writeback_requested", { action: "reattempt", idempotency_key: "k1" }),
      ev("writeback_unconfirmed", { action: "reattempt", idempotency_key: "k1", attempts: 2, reason: "deadline", op_id: 9, landed: "unknown", error: "x" }),
    ]);
    const c = (x as { chain: WriteChain }).chain;
    expect(c).toMatchObject({ status: "pending", statusWord: "Not confirmed yet", landed: "unknown", opId: 9, reason: "deadline" });
  });
  it("keeps separate keys separate, and blocked events (no key) standalone", () => {
    const entries = buildTrace([
      ev("writeback_requested", { action: "reattempt", idempotency_key: "a" }),
      ev("writeback_blocked", { action: "reattempt", reason: "reattempt_already_booked", existing_op: 3, existing_status: "succeeded" }),
      ev("writeback_requested", { action: "opt_out", idempotency_key: "b" }),
      ev("writeback_cancelled", { action: "reattempt", idempotency_key: "a", op_id: 4, reason: "declined", landed: "no" }),
    ]);
    expect(entries.map((x) => x.kind)).toEqual(["chain", "event", "chain"]);
    const a = (entries[0] as { chain: WriteChain }).chain;
    expect(a).toMatchObject({ status: "blocked", statusWord: "Cancelled, not sent" });
  });
  it("attaches retry_applied / retry_hook_failed to the chain of their op", () => {
    const entries = buildTrace(
      [
        ev("writeback_requested", { action: "reattempt", idempotency_key: "k" }),
        ev("writeback_succeeded", { action: "reattempt", idempotency_key: "k", attempts: 2, via: "retry" }),
        ev("retry_hook_failed", { op_id: 5, error_id: "abc" }),
        ev("retry_hook_failed", { op_id: 99, error_id: "def" }),
      ],
      [{ ...C6_4_DETAIL.ops[0]!, id: 5, idempotency_key: "k" }],
    );
    expect(entries).toHaveLength(2);
    const c = (entries[0] as { chain: WriteChain }).chain;
    expect(c.retryNotes.map((n) => n.detail.error_id)).toEqual(["abc"]);
    expect(c.opId).toBe(5);
    expect(entries[1]).toMatchObject({ kind: "event", step: { title: "Conversation not updated" } });
  });
  it("a write that succeeded stays done even if a later event repeats an older status", () => {
    const [x] = buildTrace([
      ev("writeback_verified", { action: "reattempt", idempotency_key: "z", attempts: 1 }),
      ev("writeback_unconfirmed", { action: "reattempt", idempotency_key: "z", landed: "unknown" }),
    ]);
    expect((x as { chain: WriteChain }).chain.status).toBe("done");
  });
});

describe("mergeThread (C6.6: created_at, then message before event, then id)", () => {
  it("orders the C6.5 and C6.6 examples", () => {
    const merged = mergeThread(C6_5_MESSAGES.items, C6_6_TIMELINE.items);
    const at1940 = merged.filter((x) => (x.kind === "message" ? x.message.created_at : x.event.created_at) === "2026-12-23T04:19:40Z");
    expect(at1940.map((x) => (x.kind === "message" ? `m${x.message.id}` : `e${x.event.id}`))).toEqual(["m119", "e333", "e334", "e335"]);
    expect(merged[0]).toMatchObject({ kind: "event", event: { id: 331 } });
    expect(merged[merged.length - 1]).toMatchObject({ kind: "message", message: { id: 120 } });
  });
});

describe("demo chaos in the trace (C8.5 chaos_lost_response)", () => {
  const K = "ndr-chaoskey";
  const base = { action: "reattempt", payload: { date: "2026-12-24", slot: "morning" }, idempotency_key: K, op_id: 7 };

  it("a replayed recovery is done, flagged as chaos, and says one booking", () => {
    const entries = buildTrace([
      ev("writeback_requested", base),
      ev("writeback_succeeded", { ...base, attempts: 2, replayed: true, chaos_lost_response: true }),
    ]);
    const c = entries.find((x) => x.kind === "chain");
    expect(c?.kind).toBe("chain");
    if (c?.kind !== "chain") return;
    expect(c.chain.chaos).toBe(true);
    expect(c.chain.status).toBe("done");
    expect(chaosNote(c.chain)).toMatch(/same key.*replayed.*one booking/);
  });

  it("a verified recovery names the read-back", () => {
    const [c] = buildTrace([ev("writeback_verified", { ...base, attempts: 1, chaos_lost_response: true })]);
    if (c?.kind !== "chain") throw new Error("chain expected");
    expect(chaosNote(c.chain)).toMatch(/read-back found the booking/);
  });

  it("an unconfirmed chaos chain never reads as done", () => {
    const [c] = buildTrace([ev("writeback_unconfirmed", { ...base, attempts: 2, chaos_lost_response: true, landed: "unknown" })]);
    if (c?.kind !== "chain") throw new Error("chain expected");
    expect(c.chain.status).toBe("pending");
    expect(chaosNote(c.chain)).toMatch(/Not confirmed yet/);
  });

  it("no flag, no note; a standalone write event lists the chaos field", () => {
    const [c] = buildTrace([ev("writeback_succeeded", { ...base, attempts: 1 })]);
    if (c?.kind !== "chain") throw new Error("chain expected");
    expect(chaosNote(c.chain)).toBeNull();
    const step = describeEvent(ev("writeback_succeeded", { ...base, attempts: 2, chaos_lost_response: true }));
    expect(step.fields.some((f) => f.label === "Chaos")).toBe(true);
  });
});
