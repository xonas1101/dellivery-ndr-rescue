import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { exampleThread, nextDeliveryDate } from "./homeExample";
import type { Language } from "./types";

const LANGS: Language[] = ["en", "hi", "hinglish", "ta"];

describe("nextDeliveryDate", () => {
  it("is tomorrow in IST, also when UTC is still on the day before", () => {
    expect(nextDeliveryDate(new Date("2026-12-23T06:00:00Z"))).toBe("2026-12-24");
    expect(nextDeliveryDate(new Date("2026-12-22T19:00:00Z"))).toBe("2026-12-24");
  });
  it("skips Sunday", () => {
    expect(nextDeliveryDate(new Date("2026-12-26T06:00:00Z"))).toBe("2026-12-28");
  });
});

describe("exampleThread", () => {
  it("claims a booking only after the yes", () => {
    for (const l of LANGS) {
      const texts = (a: "yes" | "no" | null) => exampleThread(l, "2026-12-24", a).lines.map((x) => x.text);
      const booked = texts("yes").at(-1)!;
      expect(texts(null)).toHaveLength(3);
      expect(texts(null)).not.toContain(booked);
      expect(texts("no")).not.toContain(booked);
    }
  });

  it("uses the agent's own replies, word for word", () => {
    // Join Python's adjacent string literals, and the shared "Correct?" the confirm-back ends with.
    const py = readFileSync(fileURLToPath(new URL("../../../backend/app/agent/templates.py", import.meta.url)), "utf8").replace(/"\s*\n\s*"/g, "");
    for (const l of LANGS) {
      const ask = new RegExp(`_CONFIRM = \\{.*"${l}": "([^"]+)"`).exec(py)![1]!;
      const source = py.replaceAll(`" + _CONFIRM["${l}"]`, `${ask}"`);
      const when = exampleThread(l, "2026-12-24", null).lines[1]!.text;
      const agent = (["yes", "no"] as const).flatMap((a) => exampleThread(l, "2026-12-24", a).lines.filter((x) => x.from === "agent"));
      for (const { text } of agent) expect(source).toContain(`"${text.replace("Wakefit", "{brand}").replace(when, "{when}")}"`);
    }
  });
});
