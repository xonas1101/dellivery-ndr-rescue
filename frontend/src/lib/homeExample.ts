import { SLOT_LABELS, formatChipDate } from "./chatLabels";
import type { Language } from "./types";

/** The customer's answer to the confirm-back in the home page example; null until they answer. */
export type Answer = "yes" | "no" | null;

const DAY_MS = 86_400_000;

/** Tomorrow in IST, or Monday when that is a Sunday: always a date the TMS would accept. */
export function nextDeliveryDate(now: Date): string {
  const ist = new Date(now.getTime() + 5.5 * 3_600_000 + DAY_MS);
  if (ist.getUTCDay() === 0) ist.setTime(ist.getTime() + DAY_MS);
  return ist.toISOString().slice(0, 10);
}

/** What each language calls itself. */
export const NATIVE_NAME: Record<Language, string> = { en: "English", hi: "हिन्दी", hinglish: "Hinglish", ta: "தமிழ்" };

// The agent's real replies, copied from backend/app/agent/templates.py (greeting_not_reachable,
// confirm_reattempt, success_reattempt, declined). homeExample.test.ts fails when they drift apart.
const COPY: Record<Language, { greeting: string; confirm: (when: string) => string; booked: (when: string) => string; declined: string; yes: string; no: string }> = {
  en: {
    greeting:
      "Hello from Dellivery. We could not deliver your Wakefit order because we could not reach you. When should we deliver again? Please tell us a day (within the next 3 days, not Sunday) and a time: morning, afternoon or evening.",
    confirm: (when) => `We will deliver again on ${when}. Correct?`,
    booked: (when) => `Done. Delivery booked: ${when}. Thank you!`,
    declined: "Okay, nothing has been changed. Please tell us the correct details.",
    yes: "Yes",
    no: "No",
  },
  hi: {
    greeting:
      "नमस्ते, यह Dellivery है। आपसे संपर्क नहीं हो पाया, इसलिए आपका Wakefit ऑर्डर डिलीवर नहीं हुआ। हम दोबारा कब डिलीवर करें? अगले 3 दिनों में कोई दिन (रविवार नहीं) और समय बताइए: सुबह, दोपहर या शाम।",
    confirm: (when) => `दोबारा डिलीवरी: ${when}। सही है?`,
    booked: (when) => `हो गया। डिलीवरी बुक हो गई: ${when}। धन्यवाद!`,
    declined: "ठीक है, कुछ नहीं बदला गया। कृपया सही जानकारी बताइए।",
    yes: "हाँ",
    no: "नहीं",
  },
  hinglish: {
    greeting:
      "Namaste, Dellivery se. Aapse baat nahi ho payi, isliye aapka Wakefit order deliver nahi hua. Hum dobara kab deliver karein? Agle 3 din mein koi din (Sunday nahi) aur time batayein: subah, dopahar ya shaam.",
    confirm: (when) => `Dobara delivery: ${when}. Sahi hai?`,
    booked: (when) => `Ho gaya. Delivery book ho gayi: ${when}. Dhanyavaad!`,
    declined: "Theek hai, kuch nahi badla gaya. Please sahi details batayein.",
    yes: "Haan",
    no: "Nahi",
  },
  ta: {
    greeting:
      "வணக்கம், Dellivery-இலிருந்து. உங்களைத் தொடர்பு கொள்ள முடியவில்லை, அதனால் உங்கள் Wakefit ஆர்டர் டெலிவரி ஆகவில்லை. மீண்டும் எப்போது டெலிவரி செய்யலாம்? அடுத்த 3 நாட்களில் ஒரு நாள் (ஞாயிறு தவிர) மற்றும் நேரம் சொல்லுங்கள்: காலை, மதியம் அல்லது மாலை.",
    confirm: (when) => `மீண்டும் டெலிவரி: ${when}. சரியா?`,
    booked: (when) => `முடிந்தது. டெலிவரி பதிவு செய்யப்பட்டது: ${when}. நன்றி!`,
    declined: "சரி, எதுவும் மாற்றப்படவில்லை. சரியான விவரங்களைச் சொல்லுங்கள்.",
    yes: "ஆம்",
    no: "இல்லை",
  },
};

export type ExampleLine = { from: "agent" | "customer"; text: string };

/** The example thread for a language, up to and including the reply to `answer`. */
export function exampleThread(language: Language, date: string, answer: Answer): { lines: ExampleLine[]; yes: string; no: string } {
  const c = COPY[language];
  const when = `${formatChipDate(date, language)}, ${SLOT_LABELS[language].morning}`;
  const lines: ExampleLine[] = [
    { from: "agent", text: c.greeting },
    { from: "customer", text: when },
    { from: "agent", text: c.confirm(when) },
  ];
  if (answer === "yes") lines.push({ from: "customer", text: c.yes }, { from: "agent", text: c.booked(when) });
  if (answer === "no") lines.push({ from: "customer", text: c.no }, { from: "agent", text: c.declined });
  return { lines, yes: c.yes, no: c.no };
}
