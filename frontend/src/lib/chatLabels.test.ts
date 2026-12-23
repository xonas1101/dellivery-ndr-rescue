import { describe, expect, it } from "vitest";
import { PENDING_LABEL, formatChipDate } from "./chatLabels";

describe("formatChipDate matches slots.format_date", () => {
  it("formats in each script with the computed weekday", () => {
    expect(formatChipDate("2026-12-24", "en")).toBe("Thu 24 Dec");
    expect(formatChipDate("2026-12-24", "hi")).toBe("गुरुवार, 24 दिसंबर");
    expect(formatChipDate("2026-12-24", "hinglish")).toBe("Guruvaar, 24 Dec");
    expect(formatChipDate("2026-12-24", "ta")).toBe("வியாழன், 24 டிசம்பர்");
    expect(formatChipDate("2026-12-27", "en")).toBe("Sun 27 Dec");
  });
});

describe("PENDING_LABEL", () => {
  it("has a separate word for sending, not sent and not confirmed in each language", () => {
    for (const lang of ["en", "hi", "hinglish", "ta"] as const) {
      expect(new Set([PENDING_LABEL.sending[lang], PENDING_LABEL.failed[lang], PENDING_LABEL.unconfirmed[lang]]).size).toBe(3);
    }
    expect(PENDING_LABEL.unconfirmed.en).toBe("Not confirmed");
  });
});
