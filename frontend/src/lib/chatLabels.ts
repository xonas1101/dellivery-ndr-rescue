import type { Language } from "./types";

// Copied from backend/app/agent/slots.py (_WEEKDAY_NAMES, _MONTH_NAMES, SLOT_LABELS) so chips
// read exactly like the agent's confirm-back. Index 0 = Monday.
export const WEEKDAYS: Record<Language, readonly string[]> = {
  en: ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
  hi: ["सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"],
  hinglish: ["Somvaar", "Mangalvaar", "Budhvaar", "Guruvaar", "Shukravaar", "Shanivaar", "Ravivaar"],
  ta: ["திங்கள்", "செவ்வாய்", "புதன்", "வியாழன்", "வெள்ளி", "சனி", "ஞாயிறு"],
};

const EN_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
export const MONTHS: Record<Language, readonly string[]> = {
  en: EN_MONTHS,
  hi: ["जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर"],
  hinglish: EN_MONTHS,
  ta: ["ஜனவரி", "பிப்ரவரி", "மார்ச்", "ஏப்ரல்", "மே", "ஜூன்", "ஜூலை", "ஆகஸ்ட்", "செப்டம்பர்", "அக்டோபர்", "நவம்பர்", "டிசம்பர்"],
};

export const SLOT_LABELS: Record<Language, Record<"morning" | "afternoon" | "evening", string>> = {
  en: { morning: "morning", afternoon: "afternoon", evening: "evening" },
  hi: { morning: "सुबह", afternoon: "दोपहर", evening: "शाम" },
  hinglish: { morning: "subah", afternoon: "dopahar", evening: "shaam" },
  ta: { morning: "காலை", afternoon: "மதியம்", evening: "மாலை" },
};

/** Same output as slots.format_date: en "Wed 23 Dec", others "<weekday>, 23 <month>". */
export function formatChipDate(isoDate: string, lang: Language): string {
  const [y, m, d] = isoDate.split("-").map(Number) as [number, number, number];
  const dt = new Date(Date.UTC(y, m - 1, d, 12));
  const weekday = WEEKDAYS[lang][(dt.getUTCDay() + 6) % 7];
  const month = MONTHS[lang][m - 1];
  return lang === "en" ? `${weekday} ${d} ${month}` : `${weekday}, ${d} ${month}`;
}

export const CHAT_COPY: Record<Language, { title: string; status: string; placeholder: string; send: string; days: string; times: string }> = {
  en: { title: "Dellivery", status: "Delivery support", placeholder: "Type a message", send: "Send", days: "Pick a day", times: "Pick a time" },
  hi: { title: "Dellivery", status: "डिलीवरी सहायता", placeholder: "संदेश लिखें", send: "भेजें", days: "दिन चुनें", times: "समय चुनें" },
  hinglish: { title: "Dellivery", status: "Delivery support", placeholder: "Message likhiye", send: "Bhejein", days: "Din chuniye", times: "Time chuniye" },
  ta: { title: "Dellivery", status: "டெலிவரி உதவி", placeholder: "செய்தியை எழுதுங்கள்", send: "அனுப்பு", days: "நாளைத் தேர்வு செய்யுங்கள்", times: "நேரத்தைத் தேர்வு செய்யுங்கள்" },
};

/** State of a bubble the server has not returned yet. `unconfirmed`: it may or may not be stored. */
export const PENDING_LABEL: Record<"sending" | "failed" | "unconfirmed", Record<Language, string>> = {
  sending: { en: "Sending", hi: "भेजा जा रहा है", hinglish: "Bhej rahe hain", ta: "அனுப்பப்படுகிறது" },
  failed: { en: "Not sent", hi: "नहीं भेजा गया", hinglish: "Nahi bheja gaya", ta: "அனுப்பப்படவில்லை" },
  unconfirmed: { en: "Not confirmed", hi: "पुष्टि नहीं हुई", hinglish: "Confirm nahi hua", ta: "உறுதி செய்யப்படவில்லை" },
};
