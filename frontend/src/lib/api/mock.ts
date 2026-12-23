import { MOCK_CONVERSATIONS, MOCK_NOW, type MockRecord } from "../mock/data";
import type {
  ChangesResponse,
  ControlResponse,
  ConversationDetail,
  InboxItem,
  InboxPage,
  InboxQuery,
  Message,
  MessagesPage,
  MetricsResponse,
  OpsSendResponse,
  TimelineItem,
  TimelinePage,
  TmsHealthResponse,
} from "../types";
import { categoryOf } from "../trace";
import { ApiError, type ApiErrorExtras, type ConsoleApi } from "./client";
import { C6_8_METRICS, C6_9_TMS_HEALTH } from "./fixtures";
import { errorMessage } from "./http";

export interface MockOptions {
  /** Simulated network latency in ms (0 in tests). */
  latencyMs?: number;
  /** Make every call fail, to exercise error states. */
  fail?: boolean;
  data?: readonly MockRecord[];
  now?: number;
  /** The simulated Basic user name (C6.0); `taken_over_by` and ops message author. */
  user?: string;
}

const wait = (ms: number) => (ms > 0 ? new Promise((r) => setTimeout(r, ms)) : Promise.resolve());

/** C6.3 filters, applied client-side in the same order of meaning as the server. */
export function filterInbox(list: readonly InboxItem[], q: InboxQuery): InboxItem[] {
  const inList = <T,>(v: T, allowed: readonly T[] | undefined) => !allowed || allowed.length === 0 || allowed.includes(v);
  return list.filter(
    (c) =>
      inList(c.state, q.state) &&
      inList(c.outcome ?? "none", q.outcome as readonly string[] | undefined) &&
      inList(c.reason_code, q.reason) &&
      inList(c.language, q.language) &&
      inList(c.brand, q.brand) &&
      inList(c.channel, q.channel) &&
      inList(c.tenant, q.tenant) &&
      (q.needs_human == null || c.needs_human === q.needs_human) &&
      (q.taken_over == null || c.agent_paused === q.taken_over) &&
      (q.sla_breach == null || c.sla.breached === q.sla_breach) &&
      (!q.awb || c.awb.startsWith(q.awb)),
  );
}

/** Earliest pending SLA due time (C6.3 `sla_due`), or null when nothing is pending. */
export function slaDue(c: InboxItem): number | null {
  const due: number[] = [];
  if (c.sla.first_contact === "pending" && c.sla.first_contact_due_at) due.push(Date.parse(c.sla.first_contact_due_at));
  if (c.sla.resolve === "pending" && c.sla.resolve_due_at) due.push(Date.parse(c.sla.resolve_due_at));
  return due.length ? Math.min(...due) : null;
}

/** C6.3 sort with ties broken by id; `sla_due` puts conversations with no pending SLA last. */
export function sortInbox(list: readonly InboxItem[], sort: InboxQuery["sort"] = "last_activity", order: "asc" | "desc" = "desc"): InboxItem[] {
  const dir = order === "asc" ? 1 : -1;
  const value = (c: InboxItem): number | null => {
    switch (sort) {
      case "created_at":
        return Date.parse(c.created_at);
      case "cod_and_rto_cost_at_risk_inr":
        return c.cod_and_rto_cost_at_risk_inr;
      case "sla_due":
        return slaDue(c);
      default:
        return Date.parse(c.last_activity_at);
    }
  };
  return [...list].sort((a, b) => {
    const va = value(a);
    const vb = value(b);
    if (va == null && vb != null) return 1;
    if (vb == null && va != null) return -1;
    if (va != null && vb != null && va !== vb) return (va - vb) * dir;
    return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
  });
}

const OPEN = new Set(["OPENED", "COLLECTING", "AWAITING_CONFIRMATION", "HANDOFF"]);

export class MockConsoleApi implements ConsoleApi {
  readonly mode = "mock" as const;
  private readonly latency: number;
  private readonly fail: boolean;
  private readonly data: MockRecord[];
  private readonly clock: number;
  private readonly user: string;
  private nextFailure: ApiError | null = null;
  private tick = 0;

  constructor(opts: MockOptions = {}) {
    this.latency = opts.latencyMs ?? 0;
    this.fail = opts.fail ?? false;
    // A private copy, so writes on one instance never leak into another (or into tests).
    this.data = structuredClone([...(opts.data ?? MOCK_CONVERSATIONS)]);
    this.clock = opts.now ?? MOCK_NOW;
    this.user = opts.user ?? "ops";
  }

  now(): number {
    return this.clock;
  }

  private async gate(): Promise<void> {
    await wait(this.latency);
    if (this.fail) throw new ApiError("The console API did not respond. Check the connection.", null, "network_error");
  }

  private cursor(): string {
    const m = Math.max(0, ...this.data.flatMap((r) => r.messages.map((x) => x.id)));
    const e = Math.max(0, ...this.data.flatMap((r) => r.timeline.map((x) => x.id)));
    return `m${m}-e${e}`;
  }

  private find(id: string): MockRecord {
    const r = this.data.find((d) => d.detail.id === id);
    if (!r) throw new ApiError(errorMessage(404, "conversation_not_found", {}), 404, "conversation_not_found");
    return r;
  }

  async listConversations(q: InboxQuery = {}): Promise<InboxPage> {
    await this.gate();
    const all = this.data.map((d) => toItem(d.detail));
    const scoped = filterInbox(all, { channel: q.channel, tenant: q.tenant });
    const filtered = sortInbox(filterInbox(all, q), q.sort, q.order);
    const perPage = q.per_page ?? 50;
    const page = q.page ?? 1;
    const items = filtered.slice((page - 1) * perPage, page * perPage);
    return {
      items,
      page,
      per_page: perPage,
      total: filtered.length,
      next_page: page * perPage < filtered.length ? page + 1 : null,
      counts: {
        open: scoped.filter((c) => OPEN.has(c.state)).length,
        needs_human: scoped.filter((c) => c.needs_human).length,
        taken_over: scoped.filter((c) => c.agent_paused).length,
        sla_breached: scoped.filter((c) => c.sla.breached).length,
      },
      cursor: this.cursor(),
    };
  }

  async getConversation(id: string): Promise<ConversationDetail> {
    await this.gate();
    return { ...this.find(id).detail, cursor: this.cursor() };
  }

  async getMessages(id: string, afterId = 0): Promise<MessagesPage> {
    await this.gate();
    return { items: this.find(id).messages.filter((m) => m.id > afterId), next_after_id: null, cursor: this.cursor() };
  }

  async getTimeline(id: string, afterId = 0): Promise<TimelinePage> {
    await this.gate();
    return { items: this.find(id).timeline.filter((e) => e.id > afterId), next_after_id: null, cursor: this.cursor() };
  }

  // State-changing calls are simulated on this instance's own copy of the sample data, with
  // the C6.5/C6.7 checks in the C6.10 order, so `?mock=1` can walk through takeover, send and
  // hand-back. The sample desk user is "ops" (the contract example). Nothing leaves the page.

  /** Makes the next state-changing call fail with this error (tests, error-state reviews). */
  failNext(err: ApiError): void {
    this.nextFailure = err;
  }

  private takeFailure(): void {
    const f = this.nextFailure;
    if (f) {
      this.nextFailure = null;
      throw f;
    }
  }

  private conflict(status: number, code: string, extras: ApiErrorExtras = {}): ApiError {
    return new ApiError(errorMessage(status, code, extras), status, code, extras);
  }

  private nextEventId(): number {
    return Math.max(0, ...this.data.flatMap((r) => r.timeline.map((x) => x.id))) + 1;
  }

  private addEvent(r: MockRecord, type: string, detail: Record<string, unknown>): void {
    r.timeline.push({ id: this.nextEventId(), type, category: categoryOf(type), conversation_id: r.detail.id, created_at: this.stamp(), detail });
  }

  private stamp(): string {
    // The mock clock is frozen; each write moves a private tick on by a second so order holds.
    this.tick += 1;
    return new Date(this.clock + this.tick * 1000).toISOString().replace(/\.\d{3}Z$/, "Z");
  }

  private control(r: MockRecord): ControlResponse {
    const d = r.detail;
    d.needs_human = d.state === "HANDOFF" && !d.agent_paused;
    return { id: d.id, state: d.state, agent_paused: d.agent_paused, taken_over_by: d.taken_over_by, needs_human: d.needs_human };
  }

  async takeover(id: string): Promise<ControlResponse> {
    await this.gate();
    const r = this.find(id);
    this.takeFailure();
    const d = r.detail;
    if (d.channel === "eval") throw this.conflict(409, "eval_conversation_read_only");
    if (d.state === "CLOSED") throw this.conflict(409, "conversation_closed");
    if (d.agent_paused && d.taken_over_by && d.taken_over_by !== this.user)
      throw this.conflict(409, "taken_over_by_other", { taken_over_by: d.taken_over_by });
    if (d.agent_paused && d.taken_over_by === this.user) return this.control(r);
    d.agent_paused = true;
    d.taken_over_by = this.user;
    this.addEvent(r, "takeover", { by: this.user });
    return this.control(r);
  }

  async handBack(id: string): Promise<ControlResponse> {
    await this.gate();
    const r = this.find(id);
    this.takeFailure();
    const d = r.detail;
    if (d.channel === "eval") throw this.conflict(409, "eval_conversation_read_only");
    if (!d.agent_paused) throw this.conflict(409, "not_taken_over");
    if (d.taken_over_by && d.taken_over_by !== this.user) throw this.conflict(409, "taken_over_by_other", { taken_over_by: d.taken_over_by });
    d.agent_paused = false;
    d.taken_over_by = null;
    this.addEvent(r, "hand_back", { by: this.user });
    // C6.7.1 on_hand_back: drop a pending confirm-back, soften a HANDOFF with no open op.
    const from = d.state;
    if (from === "AWAITING_CONFIRMATION") d.state = "COLLECTING";
    this.addEvent(r, "hand_back_applied", { from_state: from, to_state: d.state, pending_dropped: from === "AWAITING_CONFIRMATION" });
    return this.control(r);
  }

  async sendOpsMessage(id: string, text: string): Promise<OpsSendResponse> {
    await this.gate();
    const r = this.find(id);
    this.takeFailure();
    const d = r.detail;
    const body = text.trim();
    if (!body || text.length > 2000) throw this.conflict(422, "invalid_request");
    if (d.channel === "eval") throw this.conflict(409, "eval_conversation_read_only");
    if (d.state === "CLOSED") throw this.conflict(409, "conversation_closed");
    if (!d.agent_paused) throw this.conflict(409, "not_taken_over");
    if (d.taken_over_by && d.taken_over_by !== this.user) throw this.conflict(409, "taken_over_by_other", { taken_over_by: d.taken_over_by });
    if (d.opted_out) throw this.conflict(409, "opted_out");
    const reasons = mockPromiseReasons(body);
    if (reasons.length) {
      this.addEvent(r, "guard_blocked", { reasons, source: "ops", by: this.user });
      throw this.conflict(422, "promise_blocked", { reasons });
    }
    const demo = r.timeline.some((e) => e.type === "ndr_received" && e.detail.source === "demo");
    const created_at = this.stamp();
    const message = {
      id: Math.max(0, ...this.data.flatMap((x) => x.messages.map((m) => m.id))) + 1,
      role: "ops" as const,
      text: body,
      language: null,
      created_at,
      author: d.taken_over_by ?? this.user,
      delivered: demo,
    };
    r.messages.push(message);
    this.addEvent(r, "ops_message", { message_id: message.id, by: message.author });
    d.last_message = { role: "ops", text: body.length > 140 ? `${body.slice(0, 140)}…` : body, created_at };
    d.last_activity_at = created_at;
    const booked = d.ops.some((o) => o.status === "succeeded" || o.status === "verified");
    const warnings = !booked && mockClaimsBooking(body) ? ["booking_claim_without_confirmed_op"] : [];
    return { message, delivered: demo, warnings };
  }

  // ---- Mock-only hooks for MockDemoApi (C8 simulated on this instance's data) --------------

  /** Adds a conversation at the top of the sample data. */
  insertRecord(r: MockRecord): void {
    this.data.unshift(r);
  }

  /** The record for an id; ApiError 404 `conversation_not_found` when unknown. */
  record(id: string): MockRecord {
    return this.find(id);
  }

  /** The next mock timestamp (frozen clock, one tick per write). */
  timestamp(): string {
    return this.stamp();
  }

  nextMessageId(): number {
    return Math.max(0, ...this.data.flatMap((x) => x.messages.map((m) => m.id))) + 1;
  }

  nextOpId(): number {
    return Math.max(0, ...this.data.flatMap((x) => x.detail.ops.map((o) => o.id))) + 1;
  }

  /** Stores a message the way the server would and updates the inbox fields it drives. */
  appendMessage(r: MockRecord, role: Message["role"], text: string, language: Message["language"], delivered = true): Message {
    const created_at = this.stamp();
    const m: Message = { id: this.nextMessageId(), role, text, language, created_at, author: null, delivered };
    r.messages.push(m);
    const d = r.detail;
    d.last_message = { role, text: text.length > 140 ? `${text.slice(0, 140)}…` : text, created_at };
    d.last_activity_at = created_at;
    if (role === "customer") d.last_customer_at = created_at;
    if (role === "agent" && !d.first_contact_at) d.first_contact_at = created_at;
    return m;
  }

  appendEvent(r: MockRecord, type: string, detail: Record<string, unknown>): TimelineItem {
    this.addEvent(r, type, detail);
    return r.timeline[r.timeline.length - 1]!;
  }

  async getMetrics(): Promise<MetricsResponse> {
    await this.gate();
    return C6_8_METRICS;
  }

  async getTmsHealth(): Promise<TmsHealthResponse> {
    await this.gate();
    return C6_9_TMS_HEALTH;
  }

  async getChanges(after: string): Promise<ChangesResponse> {
    await this.gate();
    return { items: [], cursor: after, more: false };
  }

  streamUrl(): null {
    return null;
  }
}

/** The C6.3 item fields of a C6.4 detail. */
export function toItem(d: ConversationDetail): InboxItem {
  const { outcome_detail: _o, reminder_sent_at: _r, shipment: _s, ops: _p, other_conversations: _c, cursor: _k, ...item } = d;
  return item;
}

// A small stand-in for app.safety.guard.check_promise and B-10's booking-claim list (C6.10),
// enough to show the 422 and the warning in sample mode. The server's lists are the real ones.
const MOCK_PROMISES: [string, RegExp][] = [
  ["discount", /\bdiscount\w*|\bchh?oo?t\b|छूट/i],
  ["refund", /\brefund\w*|\bmoney\s+back\b/i],
  ["cashback", /\bcash\s?back\b/i],
  ["free", /\bfree\s+(?:delivery|shipping)\b|\bfor\s+free\b/i],
  ["percent_off", /\d+\s*%/],
];

export function mockPromiseReasons(text: string): string[] {
  return MOCK_PROMISES.filter(([, re]) => re.test(text)).map(([k]) => k);
}

const MOCK_CLAIM = /\b(?:booked|confirmed|scheduled|updated|arranged)\b|ho gaya|kar diya|बुक|हो गया/i;
const MOCK_NEGATION = /\b(?:not|nahi|never)\s+(?:\S+\s+)?(?:booked|confirmed|scheduled|updated|arranged)\b|नहीं/i;

export function mockClaimsBooking(text: string): boolean {
  return MOCK_CLAIM.test(text) && !MOCK_NEGATION.test(text);
}
