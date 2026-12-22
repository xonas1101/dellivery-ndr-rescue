import { describe, expect, it } from "vitest";
import { needsHuman, slaStatus } from "./sla";
import type { ConversationSummary } from "./types";

const NOW = Date.parse("2026-12-22T10:00:00Z");
const ago = (min: number) => new Date(NOW - min * 60_000).toISOString();

function conv(p: Partial<ConversationSummary>): ConversationSummary {
  return {
    id: "x", awb: "A", brand: "B", reason_code: "COD_NOT_READY", channel: "web",
    state: "COLLECTING", outcome: null, language: "en", agent_paused: false, taken_over_by: null,
    cod_amount: 100, ndr_at: ago(10), created_at: ago(10), first_contact_at: ago(9),
    last_customer_at: null, last_agent_at: null, resolved_at: null,
    preview: null, preview_role: null, preview_language: null, ...p,
  };
}

describe("slaStatus", () => {
  it("measures first contact against 30 minutes", () => {
    expect(slaStatus(conv({ first_contact_at: null, ndr_at: ago(10) }), NOW).tone).toBe("ok");
    expect(slaStatus(conv({ first_contact_at: null, ndr_at: ago(25) }), NOW).tone).toBe("warn");
    const s = slaStatus(conv({ first_contact_at: null, ndr_at: ago(42) }), NOW);
    expect(s.tone).toBe("breach");
    expect(s.label).toBe("No contact 42m");
  });
  it("measures open conversations against 2 hours from first contact", () => {
    expect(slaStatus(conv({ first_contact_at: ago(60) }), NOW).tone).toBe("ok");
    expect(slaStatus(conv({ first_contact_at: ago(100) }), NOW).tone).toBe("warn");
    expect(slaStatus(conv({ first_contact_at: ago(121) }), NOW)).toMatchObject({ tone: "breach", label: "Open 2h 01m" });
  });
  it("reports resolution time only for rescue outcomes", () => {
    const done = conv({ state: "RESOLVED", outcome: "reattempt", first_contact_at: ago(90), resolved_at: ago(74) });
    expect(slaStatus(done, NOW)).toMatchObject({ tone: "done", label: "Resolved in 16m" });
    const slow = conv({ state: "RESOLVED", outcome: "prepaid", first_contact_at: ago(300), resolved_at: ago(100) });
    expect(slaStatus(slow, NOW).tone).toBe("breach");
  });
  it("a handoff with no ok write keeps the clock running", () => {
    const h = conv({ state: "HANDOFF", outcome: "handoff", first_contact_at: ago(150) });
    expect(slaStatus(h, NOW).tone).toBe("breach");
  });
  it("stops the clock on STOP or abuse", () => {
    expect(slaStatus(conv({ state: "CLOSED", outcome: "opt_out" }), NOW).tone).toBe("stopped");
    expect(slaStatus(conv({ state: "CLOSED", outcome: "closed" }), NOW).tone).toBe("stopped");
  });
});

describe("needsHuman", () => {
  it("is true on handoff or when ops holds the conversation", () => {
    expect(needsHuman({ state: "HANDOFF", agent_paused: false })).toBe(true);
    expect(needsHuman({ state: "COLLECTING", agent_paused: true })).toBe(true);
    expect(needsHuman({ state: "COLLECTING", agent_paused: false })).toBe(false);
  });
});
