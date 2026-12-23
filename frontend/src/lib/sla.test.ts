import { describe, expect, it } from "vitest";
import { slaStatus, writebackLabel } from "./sla";
import type { Sla } from "./types";

const NOW = Date.parse("2026-12-23T04:20:00Z");
const inMin = (min: number) => new Date(NOW + min * 60_000).toISOString();

const sla = (p: Partial<Sla>): Sla => ({
  first_contact: "met",
  first_contact_due_at: inMin(-30),
  resolve: "pending",
  resolve_due_at: inMin(60),
  breached: false,
  ...p,
});
const row = (p: Partial<Sla>, state: "COLLECTING" | "CLOSED" | "RESOLVED" = "COLLECTING") => ({ sla: sla(p), state });

describe("slaStatus reads the server's C6.3 sla object", () => {
  it("counts down to first contact and warns in the last quarter", () => {
    expect(slaStatus(row({ first_contact: "pending", first_contact_due_at: inMin(20), resolve: "n/a", resolve_due_at: null }), NOW)).toMatchObject({ tone: "ok", label: "Contact due 20m" });
    expect(slaStatus(row({ first_contact: "pending", first_contact_due_at: inMin(5), resolve: "n/a", resolve_due_at: null }), NOW).tone).toBe("warn");
  });
  it("counts down to resolve once contacted", () => {
    expect(slaStatus(row({ resolve_due_at: inMin(61) }), NOW)).toMatchObject({ tone: "ok", label: "Resolve due 1h 01m" });
    expect(slaStatus(row({ resolve_due_at: inMin(20) }), NOW).tone).toBe("warn");
  });
  it("shows the server's breach, whichever part breached", () => {
    expect(slaStatus(row({ first_contact: "breached", breached: true }), NOW)).toMatchObject({ tone: "breach", label: "Contact late" });
    expect(slaStatus(row({ resolve: "breached", breached: true }), NOW)).toMatchObject({ tone: "breach", label: "Resolve late" });
  });
  it("reports met and n/a without a clock", () => {
    expect(slaStatus(row({ resolve: "met" }, "RESOLVED"), NOW).tone).toBe("done");
    expect(slaStatus(row({ resolve: "n/a", resolve_due_at: null }, "CLOSED"), NOW).tone).toBe("stopped");
  });
  it("matches the C6.3 example row", () => {
    const s = slaStatus(
      { state: "HANDOFF", sla: { first_contact: "met", first_contact_due_at: "2026-12-23T04:40:00Z", resolve: "pending", resolve_due_at: "2026-12-23T06:15:01Z", breached: false } },
      NOW,
    );
    expect(s).toMatchObject({ tone: "ok", label: "Resolve due 1h 55m" });
  });
});

describe("writebackLabel never calls an unconfirmed write done", () => {
  it("only succeeded and verified read as written", () => {
    expect(writebackLabel({ latest_action: "reattempt", latest_status: "succeeded", unresolved_ops: 0 })?.tone).toBe("done");
    expect(writebackLabel({ latest_action: "reattempt", latest_status: "verified", unresolved_ops: 0 })?.tone).toBe("done");
    expect(writebackLabel({ latest_action: "reattempt", latest_status: "pending", unresolved_ops: 1 })).toEqual({ tone: "pending", text: "Not confirmed" });
    expect(writebackLabel({ latest_action: "reattempt", latest_status: "failed", unresolved_ops: 2 })?.text).toBe("2 writes not confirmed");
    expect(writebackLabel({ latest_action: null, latest_status: null, unresolved_ops: 0 })).toBeNull();
  });
  it("an unresolved write is never hidden behind a later status", () => {
    for (const latest_status of ["succeeded", "verified", "rejected"] as const) {
      expect(writebackLabel({ latest_action: "reattempt", latest_status, unresolved_ops: 1 })).toEqual({ tone: "pending", text: "Not confirmed" });
    }
    expect(writebackLabel({ latest_action: "reattempt", latest_status: "succeeded", unresolved_ops: 2 })).toEqual({ tone: "pending", text: "2 writes not confirmed" });
    expect(writebackLabel({ latest_action: "reattempt", latest_status: "rejected", unresolved_ops: 0 })).toEqual({ tone: "blocked", text: "Rejected" });
  });
});
