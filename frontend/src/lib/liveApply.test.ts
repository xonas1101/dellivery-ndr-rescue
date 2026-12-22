import { describe, expect, it } from "vitest";
import { C6_3_INBOX, C6_4_DETAIL, C6_5_MESSAGES, C6_6_TIMELINE, C7_2_CHANGES } from "./api/fixtures";
import { applyToBundle, applyToPage, needsDetailRefresh, type Bundle } from "./liveApply";
import type { LiveEvent } from "./types";

const bundle = (): Bundle => ({ detail: C6_4_DETAIL, messages: C6_5_MESSAGES.items.slice(0, 2), timeline: C6_6_TIMELINE.items.slice(0, 3) });

describe("applyToBundle", () => {
  it("appends a new message from the C7.2 example in id order, without conversation_id", () => {
    const b = applyToBundle(bundle(), C7_2_CHANGES.items[0]!);
    expect(b.messages.map((m) => m.id)).toEqual([118, 119, 121]);
    expect(b.messages.at(-1)).not.toHaveProperty("conversation_id");
  });
  it("never adds the same message twice, nor one for another conversation", () => {
    const e = C7_2_CHANGES.items[0]!;
    const once = applyToBundle(bundle(), e);
    expect(applyToBundle(once, e)).toBe(once);
    const other = { ...e, data: { ...e.data, conversation_id: "someone-else" } } as LiveEvent;
    expect(applyToBundle(bundle(), other).messages).toHaveLength(2);
  });
  it("adds timeline rows of this conversation and shipment-level rows (conversation_id null)", () => {
    const t = C6_6_TIMELINE.items[8]!;
    const b = applyToBundle(bundle(), { event: "timeline", id: "m120-e340", data: t });
    expect(b.timeline.map((x) => x.id)).toEqual([331, 332, 333, 340]);
    const shipmentRow = { ...C6_6_TIMELINE.items[0]!, id: 400 };
    expect(applyToBundle(b, { event: "timeline", id: "x", data: shipmentRow }).timeline.at(-1)!.id).toBe(400);
  });
  it("merges a conversation snapshot into the detail and keeps shipment and ops", () => {
    const snap = { ...C6_3_INBOX.items[0]!, state: "RESOLVED" as const, outcome: "reattempt" as const };
    const b = applyToBundle(bundle(), { event: "conversation", id: "x", data: snap });
    expect(b.detail.state).toBe("RESOLVED");
    expect(b.detail.ops).toBe(C6_4_DETAIL.ops);
    expect(b.detail.shipment).toBe(C6_4_DETAIL.shipment);
  });
  it("asks for a detail refresh only after write-back or retry events", () => {
    expect(needsDetailRefresh({ event: "timeline", id: "x", data: C6_6_TIMELINE.items[8]! })).toBe(true);
    expect(needsDetailRefresh({ event: "timeline", id: "x", data: C6_6_TIMELINE.items[2]! })).toBe(false);
    expect(needsDetailRefresh(C7_2_CHANGES.items[0]!)).toBe(false);
  });
});

describe("applyToPage", () => {
  it("replaces a row in place, or reports that it is not on the page", () => {
    const snap = { ...C6_3_INBOX.items[0]!, state: "RESOLVED" as const };
    const r = applyToPage(C6_3_INBOX, snap);
    expect(r.found).toBe(true);
    expect(r.page.items[0]!.state).toBe("RESOLVED");
    expect(applyToPage(C6_3_INBOX, { ...snap, id: "other" }).found).toBe(false);
  });
});
