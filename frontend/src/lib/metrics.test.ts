import { describe, expect, it } from "vitest";
import { C6_8_METRICS } from "./api/fixtures";
import { formatRupees, formatSeconds, funnelSteps, targetRows } from "./metrics";
import type { MetricsResponse } from "./types";

const row = (m: MetricsResponse, key: string) => targetRows(m).find((r) => r.key === key)!;

describe("targetRows on the C6.8 example", () => {
  const m = C6_8_METRICS;
  it("covers every pilot target in order", () => {
    expect(targetRows(m).map((r) => r.key)).toEqual([
      "rto_requested_rate",
      "reattempt_success",
      "median_time_to_resolve_s",
      "first_contact_within_30m",
      "first_contact_from_ingest_within_30m",
      "inr_per_rescue",
      "duplicate_reattempt_ndrs",
    ]);
  });
  it("never compares requested RTO with the 31% baseline", () => {
    const r = row(m, "rto_requested_rate");
    expect(r.status).toBe("unmeasured");
    expect(r.actual).toBe("7.9% asked for RTO");
    expect(r.note).toMatch(/not compared/);
  });
  it("re-attempt success is unmeasured with the server's note", () => {
    const r = row(m, "reattempt_success");
    expect(r).toMatchObject({ status: "unmeasured", target: "> 70%" });
    expect(r.note).toBe(m.reattempt_success_note);
  });
  it("median resolve 312 s vs 2 h is met", () => {
    expect(row(m, "median_time_to_resolve_s")).toMatchObject({ actual: "5m 12s", target: "< 2h", status: "met" });
  });
  it("first contact 97.3% vs 95% is met; from ingest 100%", () => {
    expect(row(m, "first_contact_within_30m")).toMatchObject({ actual: "97.3%", target: "≥ 95%", status: "met" });
    expect(row(m, "first_contact_from_ingest_within_30m")).toMatchObject({ actual: "100%", status: "met" });
  });
  it("₹ per rescue 0.088 vs ₹10 is met, with the cost breakdown", () => {
    const r = row(m, "inr_per_rescue");
    expect(r).toMatchObject({ actual: "₹0.09", target: "≤ ₹10.00", status: "met" });
    expect(r.note).toMatch(/÷ 21 rescued/);
  });
  it("zero double bookings is met", () => {
    expect(row(m, "duplicate_reattempt_ndrs")).toMatchObject({ actual: "0", status: "met" });
  });
});

describe("targetRows edge cases", () => {
  const base = C6_8_METRICS;
  it("misses are reported as missed", () => {
    const m: MetricsResponse = { ...base, median_time_to_resolve_s: 9000, first_contact_within_30m: 0.5, cost: { ...base.cost, inr_per_rescue: 12.5 }, writeback: { ...base.writeback, duplicate_reattempt_ndrs: 1 } };
    expect(row(m, "median_time_to_resolve_s").status).toBe("missed");
    expect(row(m, "first_contact_within_30m").status).toBe("missed");
    expect(row(m, "inr_per_rescue").status).toBe("missed");
    expect(row(m, "duplicate_reattempt_ndrs").status).toBe("missed");
  });
  it("nulls (nothing rescued, no resolves) read as no data, never as met", () => {
    const m: MetricsResponse = { ...base, median_time_to_resolve_s: null, first_contact_within_30m: null, cost: { ...base.cost, inr_per_rescue: null } };
    for (const k of ["median_time_to_resolve_s", "first_contact_within_30m", "inr_per_rescue"]) expect(row(m, k)).toMatchObject({ status: "unmeasured", actual: "No data yet", bar: null });
  });
  it("a reported re-attempt success is compared with > 70%", () => {
    expect(row({ ...base, reattempt_success: 0.75 }, "reattempt_success").status).toBe("met");
    expect(row({ ...base, reattempt_success: 0.7 }, "reattempt_success").status).toBe("missed");
  });
  it("bullet positions stay within 0..1", () => {
    const m: MetricsResponse = { ...base, median_time_to_resolve_s: 20000 };
    const b = row(m, "median_time_to_resolve_s").bar!;
    expect(b.actual).toBe(1);
    expect(b.target).toBeLessThan(1);
  });
});

describe("funnelSteps", () => {
  it("keeps the C6.8 order and computes shares", () => {
    const f = funnelSteps(C6_8_METRICS);
    expect(f.map((s) => s.value)).toEqual([40, 38, 37, 30, 24, 21]);
    expect(f[0]).toMatchObject({ ofTop: 1, ofPrev: null });
    expect(f[5]!.ofPrev).toBeCloseTo(21 / 24);
  });
  it("an empty window gives zero bars and no division by zero", () => {
    const zero = { ndrs_ingested: 0, conversations: 0, contacted: 0, replied: 0, outcome_collected: 0, rescued: 0 };
    const f = funnelSteps({ ...C6_8_METRICS, funnel: zero });
    expect(f.every((s) => s.ofTop === 0)).toBe(true);
    expect(f.every((s) => s.ofPrev === null)).toBe(true);
  });
});

describe("formatters", () => {
  it("formatSeconds", () => {
    expect(formatSeconds(42)).toBe("42s");
    expect(formatSeconds(312)).toBe("5m 12s");
    expect(formatSeconds(7200)).toBe("2h");
    expect(formatSeconds(3840)).toBe("1h 04m");
  });
  it("formatRupees", () => {
    expect(formatRupees(0.088)).toBe("₹0.09");
    expect(formatRupees(1674)).toBe("₹1,674");
  });
});
