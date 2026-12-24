import type { Language } from "../types";

/**
 * How a server mask token (C6.1, `[ADDR_1]`) is said. The server hides the value from this page,
 * so the voice names what is hidden, as the chat bubble does. Leaving it out would make an address
 * confirm-back sound complete when it is not.
 */
const HIDDEN: Record<Language, { of: (what: string) => string; other: string; kinds: Record<string, string> }> = {
  en: {
    of: (w) => `hidden ${w}`,
    other: "detail",
    kinds: { ADDR: "address", HOUSE: "house number", PIN: "pincode", PHONE: "phone number", NAME: "name", NUM: "number", EMAIL: "email", LANDMARK: "landmark" },
  },
  hinglish: {
    of: (w) => `chhupa hua ${w}`,
    other: "detail",
    kinds: { ADDR: "address", HOUSE: "house number", PIN: "pincode", PHONE: "phone number", NAME: "naam", NUM: "number", EMAIL: "email", LANDMARK: "landmark" },
  },
  hi: {
    of: (w) => `छिपा हुआ ${w}`,
    other: "विवरण",
    kinds: { ADDR: "पता", HOUSE: "मकान नंबर", PIN: "पिनकोड", PHONE: "फ़ोन नंबर", NAME: "नाम", NUM: "नंबर", EMAIL: "ईमेल", LANDMARK: "लैंडमार्क" },
  },
  ta: {
    of: (w) => `மறைக்கப்பட்ட ${w}`,
    other: "விவரம்",
    kinds: { ADDR: "முகவரி", HOUSE: "வீட்டு எண்", PIN: "பின்கோடு", PHONE: "தொலைபேசி எண்", NAME: "பெயர்", NUM: "எண்", EMAIL: "மின்னஞ்சல்", LANDMARK: "அடையாள இடம்" },
  },
};

// The tokens `lib/masked.ts` recognises: any numbered tag, or a known one without its number.
// A run is tokens next to each other, with only spaces or commas between them.
const TOKEN = `\\[(?:[A-Z]+_\\d+|${Object.keys(HIDDEN.en.kinds).join("|")})\\]`;
const TOKENS = new RegExp(`${TOKEN}(?:[\\s,]*${TOKEN})*`, "g");

function sayHidden(run: string, language: Language): string {
  const { of, other, kinds } = HIDDEN[language];
  const names = [...run.matchAll(/\[([A-Z]+)/g)].map((m) => of(kinds[m[1]!] ?? other));
  return names.filter((n, i) => n !== names[i - 1]).join(", ");
}

const DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
const full = (names: string[], short: string) => names.find((n) => n.startsWith(short))!;
const SHORT_DAY = new RegExp(`\\b(${DAYS.map((d) => d.slice(0, 3)).join("|")})(?= \\d{1,2}\\b)`, "g");
const SHORT_MONTH = new RegExp(`(\\b\\d{1,2} )(${MONTHS.map((m) => m.slice(0, 3)).join("|")})\\b`, "g");

/** "Thu 24 Dec" is said "Thursday 24 December": voices read the short forms letter for letter. */
function sayDates(text: string): string {
  return text.replace(SHORT_DAY, (d) => full(DAYS, d)).replace(SHORT_MONTH, (_, day: string, m: string) => day + full(MONTHS, m));
}

/**
 * The server's text as it is spoken: mask tokens become words, short day and month names in dates are
 * said in full, and links, emoji, markdown and
 * drawing symbols are removed. Other letters, digits, ₹ and punctuation stay as they are. Never
 * strip U+200C/U+200D on their own: Devanagari needs them.
 */
export function cleanForSpeech(text: string, language: Language): string {
  return sayDates(text
    .replace(/\[([^\]\n]+)\]\((?:https?:\/\/|www\.)[^\s)]+\)/g, "$1")
    .replace(/(?:https?:\/\/|www\.)\S*[^\s.,;:!?।)]/gi, "")
    .replace(TOKENS, (run) => sayHidden(run, language))
    .replace(/[\p{Extended_Pictographic}\p{Regional_Indicator}](?:[\uFE0F\u200D\p{Emoji_Modifier}\p{Extended_Pictographic}])*/gu, "")
    .replace(/[\uFE0E\uFE0F\u20E3]/g, "")
    .replace(/^\s*[-•●▪◦]\s+/gm, "")
    .replace(/_/g, " ")
    .replace(/[*~`#|<>=^\\{}[\]•●▪◦■□★☆✓✗→←↑↓⇒]/g, "")
    .replace(/\(\s*\)/g, "")
    .replace(/[ \t]+/g, " ")
    .replace(/ +([,.;:!?।)])/g, "$1")
    .replace(/ *\n\s*/g, "\n")
    .trim());
}
