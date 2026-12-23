import { describe, expect, it } from "vitest";
import { MockConsoleApi } from "./api/mock";
import { DEFAULT_VIEW, SORTS, toQuery } from "./inbox";
import { MOCK_CONVERSATIONS, type MockRecord } from "./mock/data";
import type { Outcome } from "./types";

// CONTRACTS C6.3.1 worked examples (v2.6), RTO_COST_INR = 175.
const EXAMPLES: [cod: number, outcome: Outcome | null, atRisk: number][] = [
  [2499, null, 2674],
  [1499, "handoff", 1674],
  [899, "no_reply", 1074],
  [0, null, 175],
  [1499, "reattempt", 0],
  [1499, "address_update", 0],
  [1499, "prepaid", 0],
  [1499, "rto", 0],
  [1499, "opt_out", 0],
  [1499, "closed", 0],
];

// Stored in reverse, with ids that rise in the order of the table.
const data: MockRecord[] = EXAMPLES.map(([cod, outcome, atRisk], i) => {
  const r = structuredClone(MOCK_CONVERSATIONS[0]!);
  Object.assign(r.detail, { id: `id-${i}`, cod_amount: cod, outcome, cod_and_rto_cost_at_risk_inr: atRisk });
  return r;
}).reverse();

describe("queue sort: COD + RTO cost at risk (C6.3.1)", () => {
  const sort = SORTS.find((s) => s.value === "cod_and_rto_cost_at_risk_inr")!;

  it("is offered once, highest first, under the contract's name", () => {
    expect(sort).toEqual({ value: "cod_and_rto_cost_at_risk_inr", label: "COD + RTO cost at risk", order: "desc" });
    expect(SORTS.filter((s) => /risk|₹/i.test(s.label))).toHaveLength(1);
  });
  it("orders the worked examples, equal rupees by id ascending in both orders", async () => {
    const api = new MockConsoleApi({ data });
    const rows = async (order: "asc" | "desc") =>
      (await api.listConversations(toQuery({ ...DEFAULT_VIEW, sort: sort.value, order }))).items.map((c) => [c.id, c.cod_and_rto_cost_at_risk_inr]);
    const zeros = [4, 5, 6, 7, 8, 9].map((i) => [`id-${i}`, 0]);
    expect(await rows("desc")).toEqual([["id-0", 2674], ["id-1", 1674], ["id-2", 1074], ["id-3", 175], ...zeros]);
    expect(await rows("asc")).toEqual([...zeros, ["id-3", 175], ["id-2", 1074], ["id-1", 1674], ["id-0", 2674]]);
  });
});
