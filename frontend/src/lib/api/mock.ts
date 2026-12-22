import { MOCK_CONVERSATIONS, MOCK_NOW, type MockRecord } from "../mock/data";
import type {
  ChangesResponse,
  ControlResponse,
  ConversationDetail,
  InboxItem,
  InboxPage,
  InboxQuery,
  MessagesPage,
  MetricsResponse,
  OpsSendResponse,
  TimelinePage,
} from "../types";
import { ApiError, type ConsoleApi } from "./client";
import { C6_8_METRICS } from "./fixtures";
import { errorMessage } from "./http";

export interface MockOptions {
  /** Simulated network latency in ms (0 in tests). */
  latencyMs?: number;
  /** Make every call fail, to exercise error states. */
  fail?: boolean;
  data?: readonly MockRecord[];
  now?: number;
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
  private readonly data: readonly MockRecord[];
  private readonly clock: number;

  constructor(opts: MockOptions = {}) {
    this.latency = opts.latencyMs ?? 0;
    this.fail = opts.fail ?? false;
    this.data = opts.data ?? MOCK_CONVERSATIONS;
    this.clock = opts.now ?? MOCK_NOW;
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

  // State-changing calls are not simulated: the mock is read-only (F-03 builds those flows
  // against the real API). They answer like a server that does not have the route.
  async takeover(): Promise<ControlResponse> {
    await this.gate();
    throw new ApiError("Sample data is read-only.", 404, "Not Found");
  }

  async handBack(): Promise<ControlResponse> {
    await this.gate();
    throw new ApiError("Sample data is read-only.", 404, "Not Found");
  }

  async sendOpsMessage(): Promise<OpsSendResponse> {
    await this.gate();
    throw new ApiError("Sample data is read-only.", 404, "Not Found");
  }

  async getMetrics(): Promise<MetricsResponse> {
    await this.gate();
    return C6_8_METRICS;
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
