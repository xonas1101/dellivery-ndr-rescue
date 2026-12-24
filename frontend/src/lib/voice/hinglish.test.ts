import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { cleanForSpeech } from "./clean";
import { hinglishForHindiVoice } from "./hinglish";

const read = (p: string) => readFileSync(fileURLToPath(new URL(`../../../../backend/app/agent/${p}`, import.meta.url)), "utf8");

describe("hinglishForHindiVoice", () => {
  it("says a confirm-back in Hindi script", () => {
    expect(hinglishForHindiVoice(cleanForSpeech("Dobara delivery: Shukravaar, 25 Dec, shaam. Sahi hai?", "hinglish"))).toBe(
      "दोबारा डिलीवरी: शुक्रवार, 25 दिसंबर, शाम. सही है?",
    );
  });
  it("keeps brands and places", () => {
    expect(hinglishForHindiVoice("Aapka Wakefit order, Pune")).toBe("आपका Wakefit ऑर्डर, Pune");
  });
  it("knows every word of every Hinglish template", () => {
    const py = read("templates.py").replace(/"\s*\n\s*"/g, "");
    const texts = [...py.matchAll(/"hinglish":\s*\(?\s*"((?:[^"\\]|\\.)*)"/g)].map((m) => m[1]!);
    expect(texts.length).toBeGreaterThan(50);
    const missing = new Set(texts.flatMap((t) => hinglishForHindiVoice(t.replace(/\{\w*\}/g, "")).match(/[A-Za-z]+/g) ?? []));
    expect([...missing]).toEqual([]);
  });
  it("knows the day, month and slot names, and the words for hidden details", () => {
    const days = "Somvaar Mangalvaar Budhvaar Guruvaar Shukravaar Shanivaar Ravivaar subah dopahar shaam";
    for (const d of days.split(" ").slice(0, 7)) expect(read("slots.py")).toContain(`"${d}"`);
    const dates = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"].map((m) => `5 ${m}`).join(", ");
    const hidden = "[ADDR_1] a [HOUSE_1] b [PIN_1] c [PHONE_1] d [NAME_1] e [NUM_1] f [EMAIL_1] g [LANDMARK_1] h [X_1]";
    const said = hinglishForHindiVoice(cleanForSpeech(`${days} ${dates} ${hidden}`, "hinglish"));
    expect(said.match(/[A-Za-z]{2,}/g)).toBeNull();
  });
});
