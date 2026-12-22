import { describe, expect, it } from "vitest";
import { formatDuration, formatINR, formatSlotDate, formatTimeIST, langTag, reasonLabel, shortKey } from "./format";

describe("formatINR", () => {
  it("uses Indian digit grouping and no paise", () => {
    expect(formatINR(1499)).toBe("₹1,499");
    expect(formatINR(125000)).toBe("₹1,25,000");
    expect(formatINR(9.6)).toBe("₹10");
  });
  it("renders a dash for missing values", () => {
    expect(formatINR(null)).toBe("–");
    expect(formatINR(Number.NaN)).toBe("–");
  });
});

describe("formatDuration", () => {
  it("is compact at every scale", () => {
    expect(formatDuration(42_000)).toBe("42s");
    expect(formatDuration(7 * 60_000)).toBe("7m");
    expect(formatDuration(65 * 60_000)).toBe("1h 05m");
    expect(formatDuration((51 * 60 + 3) * 60_000)).toBe("2d 3h");
  });
  it("clamps negatives (clock skew) to zero", () => {
    expect(formatDuration(-5000)).toBe("0s");
  });
});

describe("IST dates", () => {
  it("shows wall-clock time in IST", () => {
    expect(formatTimeIST("2026-12-22T10:10:00Z")).toBe("15:40");
  });
  it("formats a TMS calendar date with its weekday, like the agent's confirm-back", () => {
    expect(formatSlotDate("2026-12-24", "morning")).toBe("Thu 24 Dec, morning");
    expect(formatSlotDate("2026-12-27")).toBe("Sun 27 Dec");
  });
  it("passes through a malformed date instead of inventing one", () => {
    expect(formatSlotDate("tomorrow", "evening")).toBe("tomorrow, evening");
  });
});

describe("shortKey", () => {
  it("keeps both ends of an idempotency key", () => {
    const k = "ndr-" + "a".repeat(30) + "c41e";
    expect(shortKey(k)).toBe("ndr-aaaa…c41e");
    expect(shortKey("ndr-short")).toBe("ndr-short");
  });
});

describe("langTag", () => {
  it("maps Hinglish to Hindi in Latin script", () => {
    expect(langTag("hinglish")).toBe("hi-Latn");
    expect(langTag("ta")).toBe("ta");
    expect(langTag("hi")).toBe("hi");
    expect(langTag(null)).toBeUndefined();
  });
});

describe("reasonLabel", () => {
  it("labels known codes and degrades for unknown ones", () => {
    expect(reasonLabel("COD_NOT_READY")).toBe("COD not ready");
    expect(reasonLabel("SOMETHING_NEW")).toBe("something new");
  });
});
