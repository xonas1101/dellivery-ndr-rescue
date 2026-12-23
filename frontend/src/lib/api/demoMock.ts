import { SLOT_LABELS, formatChipDate } from "../chatLabels";
import { MOCK_TENANT, type MockRecord } from "../mock/data";
import type {
  ChaosResponse,
  ConversationDetail,
  DemoConfig,
  DemoCreateRequest,
  DemoCreateResponse,
  DemoTurnRequest,
  DemoTurnResponse,
  Language,
  Message,
  RemindResponse,
  SlotOption,
  SlotOptionsResponse,
} from "../types";
import { ApiError } from "./client";
import { DEMO_TEXT_MAX, demoErrorMessage, type DemoApi } from "./demo";
import { C8_1_CONFIG } from "./demoFixtures";
import type { MockConsoleApi } from "./mock";

/**
 * A rolling 60 s request budget plus a minimum interval between creates, as C8 describes the
 * server's (`DEMO_BUDGET_PER_MIN`, `DEMO_MIN_INTERVAL_S`). Used only by the mock: the real
 * budget lives on the server and the console only shows what the server answers.
 */
export class DemoBudget {
  private entries: { at: number; n: number }[] = [];
  private lastCreate: number | null = null;

  constructor(
    private readonly perMin: number,
    private readonly minIntervalS: number,
  ) {}

  private prune(now: number): void {
    this.entries = this.entries.filter((e) => now - e.at < 60_000);
  }

  /** Seconds (whole, at least 1) until `n` fits, or null when it fits now. */
  private waitFor(n: number, now: number): number | null {
    this.prune(now);
    let used = this.entries.reduce((s, e) => s + e.n, 0);
    if (used + n <= this.perMin) return null;
    for (const e of this.entries) {
      used -= e.n;
      if (used + n <= this.perMin) return Math.max(1, Math.ceil((e.at + 60_000 - now) / 1000));
    }
    return 60;
  }

  /** Reserves `n`; returns null on success, else the `Retry-After` seconds. Creates check the interval first. */
  reserve(n: number, now: number, create = false): number | null {
    if (create && this.lastCreate != null) {
      const left = this.lastCreate + this.minIntervalS * 1000 - now;
      if (left > 0) return Math.max(1, Math.ceil(left / 1000));
    }
    const wait = this.waitFor(n, now);
    if (wait != null) return wait;
    this.entries.push({ at: now, n });
    if (create) this.lastCreate = now;
    return null;
  }

  used(now: number): number {
    this.prune(now);
    return this.entries.reduce((s, e) => s + e.n, 0);
  }
}

// Sample agent texts for the mock only, modelled on backend/app/agent/templates.py. The real
// texts always come from the server; the UI renders whatever text a message carries.
const GREETING: Record<Language, string> = {
  en: "Hello from Dellivery. We could not deliver your {brand} order. When should we deliver again? Please tell us a day and a time: morning, afternoon or evening.",
  hi: "नमस्ते, यह Dellivery है। आपका {brand} ऑर्डर डिलीवर नहीं हुआ। हम दोबारा कब डिलीवर करें? कोई दिन और समय बताइए: सुबह, दोपहर या शाम।",
  hinglish: "Namaste, Dellivery se. Aapka {brand} order deliver nahi hua. Hum dobara kab deliver karein? Koi din aur time batayein: subah, dopahar ya shaam.",
  ta: "வணக்கம், Dellivery-இலிருந்து. உங்கள் {brand} ஆர்டர் டெலிவரி ஆகவில்லை. மீண்டும் எப்போது டெலிவரி செய்யலாம்? ஒரு நாள் மற்றும் நேரம் சொல்லுங்கள்: காலை, மதியம் அல்லது மாலை.",
};
const CONFIRM: Record<Language, string> = {
  en: "We will deliver again on {when}. Correct?",
  hi: "दोबारा डिलीवरी: {when}। सही है?",
  hinglish: "Dobara delivery: {when}. Sahi hai?",
  ta: "மீண்டும் டெலிவரி: {when}. சரியா?",
};
const SUCCESS: Record<Language, string> = {
  en: "Done. Delivery booked: {when}. Thank you!",
  hi: "हो गया। डिलीवरी बुक हो गई: {when}। धन्यवाद!",
  hinglish: "Ho gaya. Delivery book ho gayi: {when}. Dhanyavaad!",
  ta: "முடிந்தது. டெலிவரி பதிவு செய்யப்பட்டது: {when}. நன்றி!",
};
const ASK: Record<Language, string> = {
  en: "Please pick one of these: {options}.",
  hi: "कृपया इनमें से एक चुनिए: {options}।",
  hinglish: "Please inmein se ek chuniye: {options}.",
  ta: "இவற்றில் ஒன்றைத் தேர்வு செய்யுங்கள்: {options}.",
};
const REMINDER: Record<Language, string> = {
  en: "Reminder from Dellivery: your {brand} order is still waiting for delivery. We can deliver it on a day from {first} to {last} (not Sunday). Please reply here to arrange it. Reply STOP to stop messages.",
  hi: "Dellivery की ओर से रिमाइंडर: आपका {brand} ऑर्डर अभी भी डिलीवरी के इंतज़ार में है। हम इसे {first} से {last} के बीच किसी दिन (रविवार नहीं) डिलीवर कर सकते हैं। कृपया यहाँ जवाब दें। मैसेज बंद करने के लिए STOP लिखें।",
  hinglish: "Dellivery se reminder: aapka {brand} order abhi bhi delivery ka wait kar raha hai. Hum ise {first} se {last} ke beech kisi din (Sunday nahi) deliver kar sakte hain. Please yahan reply karein. Messages band karne ke liye STOP likhein.",
  ta: "Dellivery நினைவூட்டல்: உங்கள் {brand} ஆர்டர் இன்னும் டெலிவரிக்காக காத்திருக்கிறது. {first} முதல் {last} வரை ஒரு நாளில் (ஞாயிறு தவிர) டெலிவரி செய்யலாம். இங்கே பதில் அனுப்புங்கள். செய்திகளை நிறுத்த STOP என்று அனுப்புங்கள்.",
};

const fill = (t: string, v: Record<string, string>) => t.replace(/\{(\w+)\}/g, (_, k: string) => v[k] ?? "");

const YES = new Set(["yes", "y", "ok", "okay", "haan", "han", "ha", "ji", "sahi", "theek", "हाँ", "हां", "जी", "सही", "ஆம்", "சரி"]);
const NO = new Set(["no", "nahi", "nahin", "नहीं", "இல்லை"]);
const firstWord = (t: string) => t.trim().toLowerCase().split(/[\s,.!?।]+/u)[0] ?? "";

/** The mock's stand-in for the server's mask_pii: phone numbers and pincodes become tokens. */
export function mockMask(text: string): string {
  return text.replace(/(?<!\d)\d{10}(?!\d)/g, "[PHONE_1]").replace(/(?<!\d)\d{6}(?!\d)/g, "[PIN_1]");
}

function fakeKey(seed: string): string {
  let h = 2166136261;
  let out = "";
  for (let i = 0; out.length < 64; i++) {
    h ^= seed.charCodeAt(i % seed.length) + i;
    h = Math.imul(h, 16777619) >>> 0;
    out += h.toString(16).padStart(8, "0");
  }
  return `ndr-${out.slice(0, 64)}`;
}

const isoDate = (ms: number) => new Date(ms).toISOString().slice(0, 10);

/** Bookable options after `nowMs`: the next 3 IST days, Sundays skipped, three slots each. */
export function mockSlotOptions(nowMs: number, lang: Language): SlotOption[] {
  const istToday = Date.parse(`${isoDate(nowMs + 5.5 * 3600_000)}T12:00:00Z`);
  const out: SlotOption[] = [];
  for (let i = 1; i <= 3; i++) {
    const day = istToday + i * 86_400_000;
    if (new Date(day).getUTCDay() === 0) continue;
    const date = isoDate(day);
    for (const slot of ["morning", "afternoon", "evening"] as const) {
      const label = `${formatChipDate(date, lang)}, ${SLOT_LABELS[lang][slot]}`;
      out.push({ date, slot, label, text: label });
    }
  }
  return out;
}

export interface MockDemoOptions {
  /** Wall clock for pacing and budget (the mock console clock is frozen). */
  wallNow?: () => number;
  /** Random draws for chaos. */
  random?: () => number;
  /** False simulates 501 `not_available` (C-09 `remind_now` not merged). */
  remindAvailable?: boolean;
  latencyMs?: number;
}

interface DemoState {
  pending: SlotOption | null;
}

const wait = (ms: number) => (ms > 0 ? new Promise((r) => setTimeout(r, ms)) : Promise.resolve());

/**
 * C8 simulated on a MockConsoleApi's own data, so a demo NDR made here shows up in the mock
 * queue, thread and trace too. Validation follows the C8.0 order; errors carry the C8 codes and
 * `Retry-After` values. Nothing leaves the page.
 */
export class MockDemoApi implements DemoApi {
  readonly mode = "mock" as const;
  private rate = 0;
  private readonly budget: DemoBudget;
  private readonly state = new Map<string, DemoState>();
  private readonly wallNow: () => number;
  private readonly random: () => number;
  private readonly remindAvailable: boolean;
  private readonly latency: number;
  private seq = 0;
  private nextFailure: ApiError | null = null;

  constructor(
    private readonly console: MockConsoleApi,
    opts: MockDemoOptions = {},
  ) {
    this.wallNow = opts.wallNow ?? (() => Date.now());
    this.random = opts.random ?? Math.random;
    this.remindAvailable = opts.remindAvailable ?? true;
    this.latency = opts.latencyMs ?? 0;
    this.budget = new DemoBudget(C8_1_CONFIG.budget_per_min, C8_1_CONFIG.min_interval_s);
  }

  /** Makes the next call fail with this error (tests, error-state reviews). */
  failNext(err: ApiError): void {
    this.nextFailure = err;
  }

  private async gate(): Promise<void> {
    await wait(this.latency);
    const f = this.nextFailure;
    if (f) {
      this.nextFailure = null;
      throw f;
    }
  }

  private err(status: number, code: string, retryAfter: number | null = null): ApiError {
    return new ApiError(demoErrorMessage(status, code, retryAfter), status, code, {}, retryAfter);
  }

  private demoRecord(id: string): MockRecord {
    let r: MockRecord;
    try {
      r = this.console.record(id);
    } catch {
      throw this.err(404, "conversation_not_found");
    }
    const ndr = [...r.timeline].sort((a, b) => a.id - b.id).find((e) => e.type === "ndr_received");
    if (r.detail.channel !== "web" || ndr?.detail.source !== "demo") throw this.err(404, "conversation_not_found");
    return r;
  }

  async getConfig(): Promise<DemoConfig> {
    await this.gate();
    return { ...C8_1_CONFIG, chaos: { lost_response_rate: this.rate } };
  }

  async getChaos(): Promise<ChaosResponse> {
    await this.gate();
    return { lost_response_rate: this.rate, scope: "demo_conversations" };
  }

  async setChaos(rate: number): Promise<ChaosResponse> {
    await this.gate();
    if (typeof rate !== "number" || Number.isNaN(rate) || rate < 0 || rate > 1) throw this.err(422, "invalid_request");
    this.rate = rate;
    return { lost_response_rate: this.rate, scope: "demo_conversations" };
  }

  async createNdr(req: DemoCreateRequest): Promise<DemoCreateResponse> {
    await this.gate();
    const name = req.customer_name == null ? "Demo Customer" : req.customer_name.trim();
    if (
      !C8_1_CONFIG.reason_codes.includes(req.reason_code) ||
      !C8_1_CONFIG.languages.includes(req.language) ||
      name.length < 1 ||
      name.length > 40 ||
      !/^[\p{L}\p{M} ]+$/u.test(name) ||
      !/\p{L}/u.test(name)
    )
      throw this.err(422, "invalid_request");
    const wait = this.budget.reserve(2, this.wallNow(), true);
    if (wait != null) throw this.err(429, "demo_rate_limited", wait);

    this.seq += 1;
    const id = typeof crypto !== "undefined" && "randomUUID" in crypto ? crypto.randomUUID() : `00000000-0000-4000-8000-${String(this.seq).padStart(12, "0")}`;
    const awb = `DLVDEMO${String(100000 + Math.floor(this.random() * 899999))}`;
    const created_at = this.console.timestamp();
    const lang = req.language;
    const initials = name.split(/\s+/).filter(Boolean).map((p) => `${[...p][0]!.toUpperCase()}.`).join(" ");
    const detail: ConversationDetail = {
      id,
      awb,
      brand: "DemoStore",
      reason_code: req.reason_code,
      channel: "web",
      tenant: MOCK_TENANT,
      state: "OPENED",
      outcome: null,
      language: lang,
      agent_paused: false,
      taken_over_by: null,
      needs_human: false,
      opted_out: false,
      customer_initials: initials,
      cod_amount: 899,
      cod_and_rto_cost_at_risk_inr: 899 + 175,
      last_message: null,
      writeback: { latest_action: null, latest_status: null, unresolved_ops: 0 },
      created_at,
      first_contact_at: null,
      last_customer_at: null,
      resolved_at: null,
      last_activity_at: created_at,
      sla: { first_contact: "met", first_contact_due_at: null, resolve: "pending", resolve_due_at: null, breached: false },
      outcome_detail: {},
      reminder_sent_at: null,
      shipment: {
        awb,
        ndr_id: `NDR-DEMO-${this.seq}`,
        brand: "DemoStore",
        reason_code: req.reason_code,
        courier_remark: null,
        attempt_no: 1,
        attempted_at: created_at,
        payment_mode: "COD",
        cod_amount: 899,
        tms_status: "NDR_RAISED",
        preferred_language: lang,
        customer: { initials, phone: "••••••0000" },
        address: { line1: "[HOUSE_1], [ADDR_1]", city: "Bengaluru", pincode: "560***" },
        items: [{ sku: "DEMO-1", name: "Cotton kurta", qty: 1 }],
      },
      ops: [],
      other_conversations: [],
      cursor: "",
    };
    const r: MockRecord = { detail, messages: [], timeline: [] };
    this.console.insertRecord(r);
    this.state.set(id, { pending: null });
    this.console.appendEvent(r, "ndr_received", { source: "demo", reason_code: req.reason_code, attempt_no: 1, ndr_id: detail.shipment.ndr_id });
    // The mock's ndr_received is shipment-scoped, as on the server.
    r.timeline[r.timeline.length - 1]!.conversation_id = null;
    this.console.appendEvent(r, "conversation_started", { language: lang, channel: "web" });
    const greet = this.console.appendMessage(r, "agent", fill(GREETING[lang], { brand: detail.brand }), lang);
    detail.state = "COLLECTING";
    return { conversation_id: id, awb, language: lang, messages: [greet] };
  }

  async getSlotOptions(conversationId: string): Promise<SlotOptionsResponse> {
    await this.gate();
    const r = this.demoRecord(conversationId);
    return { language: r.detail.language, options: mockSlotOptions(this.console.now(), r.detail.language) };
  }

  async playTurn(conversationId: string, body: DemoTurnRequest): Promise<DemoTurnResponse> {
    await this.gate();
    const r = this.demoRecord(conversationId);
    if (!body || typeof body.text !== "string" || !body.text.trim()) throw this.err(422, "invalid_request");
    const wait = this.budget.reserve(4, this.wallNow());
    if (wait != null) throw this.err(429, "demo_rate_limited", wait);
    const d = r.detail;
    const lang = d.language;
    const before = Math.max(0, ...r.messages.map((m) => m.id));
    this.console.appendMessage(r, "customer", mockMask(body.text.slice(0, DEMO_TEXT_MAX)), lang);
    // While a person holds the conversation the agent never replies (C1.3 rule 9).
    if (d.agent_paused || d.state === "CLOSED") return { messages: [] };
    const st = this.state.get(d.id) ?? { pending: null };
    this.state.set(d.id, st);
    const say = (text: string) => this.console.appendMessage(r, "agent", text, lang);
    const options = mockSlotOptions(this.console.now(), lang);
    const word = firstWord(body.text);
    const picked = options.find((o) => body.text.includes(o.text));

    if (d.state === "AWAITING_CONFIRMATION" && st.pending && YES.has(word)) {
      this.book(r, st.pending);
      say(fill(SUCCESS[lang], { when: st.pending.label }));
      st.pending = null;
    } else if (picked) {
      st.pending = picked;
      d.state = "AWAITING_CONFIRMATION";
      this.console.appendEvent(r, "intent", { intent: "reattempt", source: "rules" });
      this.console.appendEvent(r, "slot_checked", { date: picked.date, slot: picked.slot, result: "ok", alternative: null });
      const m = say(fill(CONFIRM[lang], { when: picked.label }));
      this.console.appendEvent(r, "confirm_back", { action: "reattempt", payload: { date: picked.date, slot: picked.slot }, message_id: m.id });
    } else {
      if (d.state === "AWAITING_CONFIRMATION" && NO.has(word)) {
        st.pending = null;
        d.state = "COLLECTING";
      }
      say(fill(ASK[lang], { options: options.slice(0, 3).map((o) => o.label).join("; ") }));
    }
    return { messages: r.messages.filter((m) => m.id > before && m.role === "agent") };
  }

  /** One re-attempt write. With chaos, the first response is "lost" and recovered (C8.5 as built). */
  private book(r: MockRecord, opt: SlotOption): void {
    const d = r.detail;
    const key = fakeKey(`${d.id}:${opt.date}:${opt.slot}`);
    const opId = this.console.nextOpId();
    const payload = { date: opt.date, slot: opt.slot };
    const requestedAt = this.console.timestamp();
    this.console.appendEvent(r, "writeback_requested", { action: "reattempt", payload, idempotency_key: key, op_id: opId });
    const chaos = this.rate > 0 && this.random() < this.rate;
    let status: "succeeded" | "verified" = "succeeded";
    let attempts = 1;
    const extra: Record<string, unknown> = {};
    if (chaos) {
      extra.chaos_lost_response = true;
      if (this.random() < 0.5) {
        status = "verified"; // the interim read-back saw the write
      } else {
        attempts = 2; // re-sent under the same key; the TMS answered with a replay
        extra.replayed = true;
      }
    }
    this.console.appendEvent(r, `writeback_${status}`, { action: "reattempt", payload, idempotency_key: key, attempts, error: null, op_id: opId, ...extra });
    const at = this.console.timestamp();
    d.ops.push({
      id: opId,
      action: "reattempt",
      payload,
      status,
      not_sent: false,
      attempts,
      executions: 1,
      idempotency_key: key,
      next_retry_at: null,
      last_error: null,
      created_at: requestedAt,
      updated_at: at,
    });
    d.state = "RESOLVED";
    d.outcome = "reattempt";
    d.resolved_at = at;
    d.cod_and_rto_cost_at_risk_inr = 0;
    d.outcome_detail = { action: "reattempt", op_id: opId, payload };
    d.writeback = { latest_action: "reattempt", latest_status: status, unresolved_ops: 0 };
    d.shipment.tms_status = "REATTEMPT_SCHEDULED";
  }

  async remind(conversationId: string): Promise<RemindResponse> {
    await this.gate();
    const r = this.demoRecord(conversationId);
    const d = r.detail;
    if (!this.remindAvailable) throw this.err(501, "not_available");
    if (d.reminder_sent_at) throw this.err(409, "reminder_already_sent");
    const last = [...r.messages].reverse().find((m) => m.role === "customer" || m.role === "agent" || m.role === "ops");
    if (d.state === "RESOLVED" || d.state === "CLOSED" || d.agent_paused || d.opted_out || last?.role === "customer")
      throw this.err(409, "reminder_not_sent");
    const lang = d.language;
    const options = mockSlotOptions(this.console.now(), lang);
    const dates = [...new Set(options.map((o) => o.date))];
    const text = fill(REMINDER[lang], {
      brand: d.brand,
      first: formatChipDate(dates[0]!, lang),
      last: formatChipDate(dates[dates.length - 1]!, lang),
    });
    const m: Message = this.console.appendMessage(r, "agent", text, lang);
    const dropped = d.state === "AWAITING_CONFIRMATION";
    if (dropped) {
      d.state = "COLLECTING";
      const st = this.state.get(d.id);
      if (st) st.pending = null;
    }
    this.console.appendEvent(r, "reminder", { message_id: m.id, ...(dropped ? { pending_dropped: true } : {}) });
    d.reminder_sent_at = m.created_at;
    return { messages: [m], reminder_sent_at: m.created_at };
  }
}
