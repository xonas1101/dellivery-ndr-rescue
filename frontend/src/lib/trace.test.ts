import { describe, expect, it } from "vitest";
import { describeEvent, isConfirmedWrite, payloadSummary } from "./trace";
import { TIMELINE_EVENT_TYPES, type TimelineEvent, type TimelineEventType } from "./types";

const ev = (type: TimelineEventType, detail: Record<string, unknown> = {}): TimelineEvent => ({
  id: 1, type, created_at: "2026-12-22T10:00:00Z", detail,
});

describe("never shows an action as done unless succeeded/verified", () => {
  it("only two event types are confirmed writes", () => {
    const done = TIMELINE_EVENT_TYPES.filter(isConfirmedWrite);
    expect(done).toEqual(["writeback_succeeded", "writeback_verified"]);
  });
  it("every other type renders with a non-done tone", () => {
    for (const t of TIMELINE_EVENT_TYPES) {
      const tone = describeEvent(ev(t, { action: "reattempt" })).tone;
      expect(tone === "done", t).toBe(isConfirmedWrite(t));
    }
  });
  it("unconfirmed is pending, not failed and not done", () => {
    const s = describeEvent(ev("writeback_unconfirmed", { action: "reattempt", reason: "deadline", landed: "unknown", attempts: 3, idempotency_key: "ndr-abc" }));
    expect(s.tone).toBe("pending");
    expect(s.title).toBe("Re-attempt not confirmed yet");
    expect(s.fields.map((f) => f.label)).toEqual(["Key", "Attempts", "Landed", "Why"]);
  });
});

describe("write-back fields", () => {
  it("shows the idempotency key and attempts", () => {
    const s = describeEvent(ev("writeback_verified", {
      action: "reattempt", payload: { date: "2026-12-24", slot: "morning" }, idempotency_key: "ndr-123", attempts: 2, error: "ReadTimeout",
    }));
    expect(s.fields).toEqual([
      { label: "Payload", value: "Thu 24 Dec, morning" },
      { label: "Key", value: "ndr-123", code: true, full: "ndr-123" },
      { label: "Attempts", value: "2" },
      { label: "Error", value: "ReadTimeout" },
    ]);
  });
  it("shows the conflicting TMS booking on a block", () => {
    const s = describeEvent(ev("writeback_blocked", {
      action: "reattempt", reason: "tms_has_reattempt", existing_op: null, tms_booking: { date: "2026-12-23", slot: "morning", count: 1 },
    }));
    expect(s.tone).toBe("blocked");
    expect(s.fields).toContainEqual({ label: "In TMS", value: "Wed 23 Dec, morning" });
  });
  it("never prints an address line, only city and pincode", () => {
    expect(payloadSummary("address", { line1: "secret", city: "Pune", pincode: "4110••" })).toBe("Pune 4110••");
  });
  it("labels a refused slot as refused, not as a write", () => {
    const s = describeEvent(ev("slot_checked", { date: "2026-12-27", slot: "morning", result: "sunday", alternative: { date: "2026-12-28", slot: "morning" } }));
    expect(s).toMatchObject({ tone: "blocked", toneWord: "Refused", title: "Slot refused: sunday" });
  });
  it("ignores unknown detail keys and survives missing ones", () => {
    expect(() => describeEvent(ev("writeback_failed", { surprise: { nested: true } }))).not.toThrow();
    expect(describeEvent(ev("takeover", {})).title).toBe("Taken over by ops");
  });
});
