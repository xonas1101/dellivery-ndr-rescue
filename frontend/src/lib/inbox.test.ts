import { describe, expect, it } from "vitest";
import { DEFAULT_VIEW, cleanAwb, isFiltered, toQuery } from "./inbox";

describe("toQuery maps the filter bar to C6.3 parameters", () => {
  it("defaults to the contract's default sort, page 1, 50 per page", () => {
    expect(toQuery(DEFAULT_VIEW)).toEqual({ sort: "last_activity", order: "desc", page: 1, per_page: 50 });
  });
  it("maps groups to needs_human, taken_over or state lists", () => {
    expect(toQuery({ ...DEFAULT_VIEW, group: "needs_human" }).needs_human).toBe(true);
    expect(toQuery({ ...DEFAULT_VIEW, group: "taken_over" }).taken_over).toBe(true);
    expect(toQuery({ ...DEFAULT_VIEW, group: "awaiting" }).state).toEqual(["AWAITING_CONFIRMATION"]);
    expect(toQuery({ ...DEFAULT_VIEW, group: "open" }).state).toEqual(["OPENED", "COLLECTING", "AWAITING_CONFIRMATION", "HANDOFF"]);
  });
  it("sends single-value lists and the SLA flag only when set", () => {
    const q = toQuery({ ...DEFAULT_VIEW, reason: "COD_NOT_READY", language: "ta", brand: "Kesar Home", channel: "eval", slaBreach: true });
    expect(q).toMatchObject({ reason: ["COD_NOT_READY"], language: ["ta"], brand: ["Kesar Home"], channel: ["eval"], sla_breach: true });
    expect(toQuery(DEFAULT_VIEW).sla_breach).toBeUndefined();
  });
  it("only sends an AWB prefix that matches the contract pattern", () => {
    expect(cleanAwb(" DLV_12-a ")).toBe("DLV_12-a");
    expect(cleanAwb("DLV 12")).toBe("");
    expect(cleanAwb("x".repeat(65))).toBe("");
    expect(toQuery({ ...DEFAULT_VIEW, awb: "bad prefix!" }).awb).toBeUndefined();
  });
  it("isFiltered ignores sort and page", () => {
    expect(isFiltered({ ...DEFAULT_VIEW, sort: "sla_due", page: 3 })).toBe(false);
    expect(isFiltered({ ...DEFAULT_VIEW, slaBreach: true })).toBe(true);
  });
});
