import { describe, expect, it } from "vitest";
import { C8_2_CREATE, C8_3_TURN, C8_6_REMIND } from "../api/demoFixtures";
import type { Language } from "../types";
import { cleanForSpeech } from "./clean";

describe("cleanForSpeech", () => {
  it.each<[string, Language, string, string]>([
    ["English date", "en", "Thu 24 Dec, morning. Is that right?", "Thursday 24 December, morning. Is that right?"],
    ["Devanagari", "hi", C8_3_TURN.messages[0]!.text, C8_3_TURN.messages[0]!.text],
    ["Hindi danda", "hi", C8_2_CREATE.messages[0]!.text + " ठीक है।", C8_2_CREATE.messages[0]!.text + " ठीक है।"],
    ["Devanagari joiners", "hi", "क्\u200Dष र्\u200Cय", "क्\u200Dष र्\u200Cय"],
    ["Tamil", "ta", "வியாழன், 24 டிசம்பர், காலை. சரியா?", "வியாழன், 24 டிசம்பர், காலை. சரியா?"],
    ["Hinglish", "hinglish", "Guruvaar, 24 Dec, subah. Sahi hai?", "Guruvaar, 24 December, subah. Sahi hai?"],
    ["reminder", "en", C8_6_REMIND.messages[0]!.text, "Reminder: we can deliver your order between Thursday 24 December and Saturday 26 December. Which day suits you?"],
    ["rupees, times and ranges stay", "en", "Pay ₹1,499 between 9:30-11 (cash/UPI).", "Pay ₹1,499 between 9:30-11 (cash/UPI)."],
    ["emoji", "en", "Done 👍🏽 see you 👨‍👩‍👧 soon ❤️ 🇮🇳", "Done see you soon"],
    ["keycap digit stays", "en", "Reply 1\uFE0F\u20E3", "Reply 1"],
    ["markdown", "en", "**Thu 24 Dec** or `morning` _slot_ ~x~", "Thursday 24 December or morning slot x"],
    ["every other short name stays", "en", "Mon works, Sun Pharma, Dec sale, May I? Sat 26 Dec to Tue 5 May", "Mon works, Sun Pharma, Dec sale, May I? Saturday 26 December to Tuesday 5 May"],
    ["bullets", "en", "Pick:\n- morning\n• evening\n# note", "Pick:\nmorning\nevening\nnote"],
    ["URL", "en", "Track it (https://example.test/a?b=1). Thanks", "Track it. Thanks"],
    ["markdown link", "en", "See [the page](https://example.test/x) now", "See the page now"],
    ["bare www", "en", "Go to www.example.test/x, please", "Go to, please"],
    ["arrows and stars", "en", "Mon → Tue ★", "Mon Tue"],
  ])("%s", (_name, lang, input, want) => {
    expect(cleanForSpeech(input, lang)).toBe(want);
  });

  it.each<[Language, string]>([
    ["en", "We will deliver to this address: hidden house number, hidden address, Pune hidden pincode. OK?"],
    ["hinglish", "We will deliver to this address: chhupa hua house number, chhupa hua address, Pune chhupa hua pincode. OK?"],
    ["hi", "We will deliver to this address: छिपा हुआ मकान नंबर, छिपा हुआ पता, Pune छिपा हुआ पिनकोड. OK?"],
    ["ta", "We will deliver to this address: மறைக்கப்பட்ட வீட்டு எண், மறைக்கப்பட்ட முகவரி, Pune மறைக்கப்பட்ட பின்கோடு. OK?"],
  ])("speaks mask tokens as words in %s", (lang, want) => {
    expect(cleanForSpeech("We will deliver to this address: [HOUSE_1], [ADDR_1], Pune [PIN_1]. OK?", lang)).toBe(want);
  });
  it("every mask kind, numbered or not, known or not, leaves no brackets, underscores or tag names", () => {
    for (const lang of ["en", "hi", "hinglish", "ta"] as const)
      for (const token of ["[PHONE_1]", "[NAME_2]", "[ADDR]", "[LANDMARK_1]", "[PIN]", "[HOUSE_10]", "[EMAIL_1]", "[NUM_3]", "[FUTURE_1]"]) {
        const said = cleanForSpeech(token, lang);
        expect(said.length, `${lang} ${token}`).toBeGreaterThan(3);
        expect(said).not.toMatch(/[[\]_]|ADDR|PIN|NUM|HOUSE|PHONE|NAME|LANDMARK|EMAIL|FUTURE|\d/);
      }
  });
  it("neighbouring tokens of one kind are said once", () => {
    expect(cleanForSpeech("At [ADDR_1], [ADDR_2] now", "en")).toBe("At hidden address now");
  });
});
