import type { Language } from "./types";

const IST = "Asia/Kolkata";

const inr = new Intl.NumberFormat("en-IN", {
  style: "currency",
  currency: "INR",
  maximumFractionDigits: 0,
});

/** ₹ with Indian digit grouping: 1499 → "₹1,499", 125000 → "₹1,25,000". */
export function formatINR(amount: number | null | undefined): string {
  if (amount == null || !Number.isFinite(amount)) return "–";
  return inr.format(Math.round(amount));
}

/** Compact elapsed time for dense rows: 42s, 7m, 1h 05m, 2d 3h. Negative clamps to 0. */
export function formatDuration(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h ${String(m % 60).padStart(2, "0")}m`;
  const d = Math.floor(h / 24);
  return `${d}d ${h % 24}h`;
}

const timeFmt = new Intl.DateTimeFormat("en-IN", {
  timeZone: IST,
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

const dayFmt = new Intl.DateTimeFormat("en-GB", {
  timeZone: IST,
  weekday: "short",
  day: "numeric",
  month: "short",
});

/** "15:42" in IST. */
export function formatTimeIST(iso: string): string {
  return timeFmt.format(new Date(iso));
}

/** "Tue 22 Dec" in IST (matches the agent's English confirm-back style). */
export function formatDayIST(iso: string): string {
  return dayFmt.format(new Date(iso)).replace(",", "");
}

/** "Tue 22 Dec, 15:42" in IST. */
export function formatDateTimeIST(iso: string): string {
  return `${formatDayIST(iso)}, ${formatTimeIST(iso)}`;
}

/** A TMS calendar date ("YYYY-MM-DD", IST) plus slot: "Wed 23 Dec, morning". */
export function formatSlotDate(date: string, slot?: string | null): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date);
  if (!m) return slot ? `${date}, ${slot}` : date;
  // Noon UTC keeps the calendar date stable in IST.
  const d = new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]), 12));
  const day = new Intl.DateTimeFormat("en-GB", {
    timeZone: "UTC",
    weekday: "short",
    day: "numeric",
    month: "short",
  })
    .format(d)
    .replace(",", "");
  return slot ? `${day}, ${slot}` : day;
}

/**
 * Shortens an idempotency key for display while keeping both ends, which is what people
 * compare by eye: "ndr-3f9a…c41e". The full key stays available as a title / copy value.
 */
export function shortKey(key: string, head = 8, tail = 4): string {
  if (key.length <= head + tail + 1) return key;
  return `${key.slice(0, head)}…${key.slice(-tail)}`;
}

/**
 * BCP 47 tag for the `lang` attribute. Hinglish is Hindi written in Latin script, so
 * screen readers and font fallback get `hi-Latn`, not `en`.
 */
export function langTag(lang: Language | null | undefined): string | undefined {
  switch (lang) {
    case "en":
      return "en";
    case "hi":
      return "hi";
    case "hinglish":
      return "hi-Latn";
    case "ta":
      return "ta";
    default:
      return undefined;
  }
}

export const LANGUAGE_LABEL: Record<Language, string> = {
  en: "English",
  hi: "Hindi",
  hinglish: "Hinglish",
  ta: "Tamil",
};

/** Short tag used in dense rows. */
export const LANGUAGE_SHORT: Record<Language, string> = {
  en: "EN",
  hi: "HI",
  hinglish: "HIN",
  ta: "TA",
};

export const REASON_LABEL: Record<string, string> = {
  CUSTOMER_NOT_REACHABLE: "Not reachable",
  ADDRESS_ISSUE: "Address issue",
  FUTURE_DELIVERY_REQUESTED: "Asked for later",
  CUSTOMER_REFUSED: "Refused",
  COD_NOT_READY: "COD not ready",
};

export function reasonLabel(code: string): string {
  return REASON_LABEL[code] ?? code.toLowerCase().replace(/_/g, " ");
}
