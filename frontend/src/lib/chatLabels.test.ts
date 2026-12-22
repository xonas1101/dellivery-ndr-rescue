import { describe, expect, it } from "vitest";
import { formatChipDate } from "./chatLabels";

describe("formatChipDate matches slots.format_date", () => {
  it("formats in each script with the computed weekday", () => {
    expect(formatChipDate("2026-12-24", "en")).toBe("Thu 24 Dec");
    expect(formatChipDate("2026-12-24", "hi")).toBe("गुरुवार, 24 दिसंबर");
    expect(formatChipDate("2026-12-24", "hinglish")).toBe("Guruvaar, 24 Dec");
    expect(formatChipDate("2026-12-24", "ta")).toBe("வியாழன், 24 டிசம்பர்");
    expect(formatChipDate("2026-12-27", "en")).toBe("Sun 27 Dec");
  });
});
