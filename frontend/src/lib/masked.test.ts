import { describe, expect, it } from "vitest";
import { C6_4_DETAIL } from "./api/fixtures";
import { splitMasked } from "./masked";

describe("splitMasked keeps the server's text and marks its mask tokens", () => {
  it("splits the C6.4 masked address line", () => {
    expect(splitMasked(C6_4_DETAIL.shipment.address.line1!)).toEqual([
      { kind: "token", token: "[HOUSE_1]", label: "house no. hidden" },
      { kind: "text", text: ", " },
      { kind: "token", token: "[ADDR_1]", label: "address hidden" },
    ]);
  });
  it("labels every documented token kind and survives unknown ones", () => {
    const parts = splitMasked("call [PHONE_1] or [NAME_2] at [PIN_1], ref [NUM_3], [WHATEVER_9]").filter((p) => p.kind === "token");
    expect(parts.map((p) => (p.kind === "token" ? p.label : ""))).toEqual(["phone hidden", "name hidden", "pincode hidden", "number hidden", "whatever hidden"]);
  });
  it("leaves plain text, brackets that are not tokens, and Indic script alone", () => {
    expect(splitMasked("kal subah [ok]")).toEqual([{ kind: "text", text: "kal subah [ok]" }]);
    expect(splitMasked("हाँ, सही है")).toEqual([{ kind: "text", text: "हाँ, सही है" }]);
    expect(splitMasked("")).toEqual([]);
  });
  it("re-joins to exactly the original text", () => {
    const t = "Flat [HOUSE_1], near [ADDR_1], [PIN_1] ok";
    expect(splitMasked(t).map((p) => (p.kind === "text" ? p.text : p.token)).join("")).toBe(t);
  });
});
