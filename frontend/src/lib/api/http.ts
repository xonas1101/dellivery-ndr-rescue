import type {
  ChangesResponse,
  ControlResponse,
  ConversationDetail,
  InboxPage,
  InboxQuery,
  MessagesPage,
  MetricsQuery,
  MetricsResponse,
  OpsSendResponse,
  TimelinePage,
  TmsHealthResponse,
} from "../types";
import { ApiError, type ApiErrorExtras, type ConsoleApi } from "./client";

/** Base path of the console API (C6). Same origin, so no host is ever configured. */
export const CONSOLE_BASE = "/api/console";

type FetchLike = (input: string, init?: RequestInit) => Promise<Response>;

export interface HttpOptions {
  /** Injected for tests; defaults to the global fetch. */
  fetch?: FetchLike;
  now?: () => number;
}

/** Builds the C6.3 query string. List values are comma-separated; empty values are dropped. */
export function inboxQueryString(q: InboxQuery = {}): string {
  const p = new URLSearchParams();
  const list = (k: string, v: readonly string[] | undefined) => {
    if (v && v.length) p.set(k, v.join(","));
  };
  list("state", q.state);
  list("outcome", q.outcome);
  list("reason", q.reason);
  list("language", q.language);
  list("brand", q.brand);
  list("channel", q.channel);
  list("tenant", q.tenant);
  if (q.needs_human != null) p.set("needs_human", String(q.needs_human));
  if (q.taken_over != null) p.set("taken_over", String(q.taken_over));
  if (q.sla_breach != null) p.set("sla_breach", String(q.sla_breach));
  if (q.awb) p.set("awb", q.awb);
  if (q.sort) p.set("sort", q.sort);
  if (q.order) p.set("order", q.order);
  if (q.page != null) p.set("page", String(q.page));
  if (q.per_page != null) p.set("per_page", String(q.per_page));
  const s = p.toString();
  return s ? `?${s}` : "";
}

function retryAfterOf(res: Response): number | null {
  const v = res.headers.get("Retry-After");
  if (!v) return null;
  const n = Number(v);
  return Number.isFinite(n) && n >= 0 ? n : null;
}

/**
 * Maps a non-2xx response to an ApiError per C6.2: body `{"detail": "<code>", ...extras}`.
 * A body that is not that shape (a proxy's HTML page, an empty body) keeps the status and
 * gets code null, so callers still branch on the status.
 */
export async function errorFromResponse(res: Response): Promise<ApiError> {
  let body: unknown = null;
  try {
    body = await res.json();
  } catch {
    body = null;
  }
  const retryAfter = retryAfterOf(res);
  if (body && typeof body === "object" && typeof (body as { detail?: unknown }).detail === "string") {
    const b = body as Record<string, unknown>;
    const code = b.detail as string;
    const extras: ApiErrorExtras = {};
    if (typeof b.param === "string") extras.param = b.param;
    if (Array.isArray(b.reasons)) extras.reasons = b.reasons.filter((r): r is string => typeof r === "string");
    if (typeof b.taken_over_by === "string") extras.taken_over_by = b.taken_over_by;
    if (typeof b.error_id === "string") extras.error_id = b.error_id;
    return new ApiError(errorMessage(res.status, code, extras), res.status, code, extras, retryAfter);
  }
  return new ApiError(errorMessage(res.status, null, {}), res.status, null, {}, retryAfter);
}

/** Plain-language text for the desk. Never echoes request input. */
export function errorMessage(status: number | null, code: string | null, extras: ApiErrorExtras): string {
  switch (code) {
    case "invalid_filter":
      return extras.param ? `The server did not accept the filter "${extras.param}".` : "The server did not accept a filter.";
    case "unauthorized":
      return "Sign-in is needed. Reload the page and enter the console user name and password.";
    case "too_many_auth_failures":
      return "Too many failed sign-ins from this network. Wait a minute, then reload.";
    case "console_auth_not_configured":
      return "Console sign-in is not configured on the server, so the console is locked.";
    case "csrf_rejected":
      return "The server refused the request as cross-site. Reload the console and try again.";
    case "conversation_not_found":
      return "No conversation has this id.";
    case "eval_conversation_read_only":
      return "Organiser test conversations are read-only.";
    case "conversation_closed":
      return "This conversation is closed.";
    case "opted_out":
      return "The customer opted out. Nothing can be sent.";
    case "not_taken_over":
      return "Take over the conversation first.";
    case "taken_over_by_other":
      return extras.taken_over_by ? `${extras.taken_over_by} holds this conversation.` : "Someone else holds this conversation.";
    case "invalid_request":
      return "The request was not valid.";
    case "promise_blocked":
      return "The text makes a promise the desk cannot make (discount, refund or free delivery). Rewrite it.";
    case "conversation_busy":
      return "The conversation is busy. Try again in a few seconds.";
    case "internal_error":
      return extras.error_id ? `The server hit an error (reference ${extras.error_id}).` : "The server hit an error.";
    case "Not Found":
      return "This console API route is not on the server yet.";
    default:
      if (status == null) return "The console API did not respond. Check the connection.";
      if (status >= 500) return `The console API answered ${status}.`;
      return `The console API refused the request (${status}).`;
  }
}

export class HttpConsoleApi implements ConsoleApi {
  readonly mode = "http" as const;
  private readonly fetchImpl: FetchLike;
  private readonly clock: () => number;

  constructor(opts: HttpOptions = {}) {
    this.fetchImpl = opts.fetch ?? ((input, init) => fetch(input, init));
    this.clock = opts.now ?? (() => Date.now());
  }

  now(): number {
    return this.clock();
  }

  /**
   * Every request is same-origin and relative. Credentials are the browser's own Basic auth
   * cache (C6.0): `credentials: "same-origin"`, nothing held here, nothing in the URL.
   * Every state-changing call sends `Content-Type: application/json` and `X-Console: 1` (C6.1).
   */
  private async request<T>(path: string, init: { method?: "GET" | "POST"; body?: unknown } = {}): Promise<T> {
    const method = init.method ?? "GET";
    const headers: Record<string, string> = { Accept: "application/json" };
    const req: RequestInit = { method, headers, credentials: "same-origin", cache: "no-store" };
    if (method !== "GET") {
      headers["Content-Type"] = "application/json";
      headers["X-Console"] = "1";
      req.body = JSON.stringify(init.body ?? {});
    }
    let res: Response;
    try {
      res = await this.fetchImpl(`${CONSOLE_BASE}${path}`, req);
    } catch {
      throw new ApiError(errorMessage(null, null, {}), null, "network_error");
    }
    if (!res.ok) throw await errorFromResponse(res);
    try {
      return (await res.json()) as T;
    } catch {
      throw new ApiError("The console API sent a response the console cannot read.", res.status, "bad_response");
    }
  }

  listConversations(query: InboxQuery = {}): Promise<InboxPage> {
    return this.request(`/conversations${inboxQueryString(query)}`);
  }

  getConversation(id: string): Promise<ConversationDetail> {
    return this.request(`/conversations/${encodeURIComponent(id)}`);
  }

  getMessages(id: string, afterId = 0, limit?: number): Promise<MessagesPage> {
    const p = new URLSearchParams({ after_id: String(afterId) });
    if (limit != null) p.set("limit", String(limit));
    return this.request(`/conversations/${encodeURIComponent(id)}/messages?${p}`);
  }

  getTimeline(id: string, afterId = 0, limit?: number): Promise<TimelinePage> {
    const p = new URLSearchParams({ after_id: String(afterId) });
    if (limit != null) p.set("limit", String(limit));
    return this.request(`/conversations/${encodeURIComponent(id)}/timeline?${p}`);
  }

  takeover(id: string): Promise<ControlResponse> {
    return this.request(`/conversations/${encodeURIComponent(id)}/takeover`, { method: "POST", body: {} });
  }

  handBack(id: string): Promise<ControlResponse> {
    return this.request(`/conversations/${encodeURIComponent(id)}/hand-back`, { method: "POST", body: {} });
  }

  sendOpsMessage(id: string, text: string): Promise<OpsSendResponse> {
    return this.request(`/conversations/${encodeURIComponent(id)}/messages`, { method: "POST", body: { text } });
  }

  getMetrics(query: MetricsQuery = {}): Promise<MetricsResponse> {
    const p = new URLSearchParams();
    if (query.since) p.set("since", query.since);
    if (query.until) p.set("until", query.until);
    if (query.channel) p.set("channel", query.channel);
    if (query.tenant) p.set("tenant", query.tenant);
    const s = p.toString();
    return this.request(`/metrics${s ? `?${s}` : ""}`);
  }

  getTmsHealth(): Promise<TmsHealthResponse> {
    return this.request("/tms-health");
  }

  getChanges(after: string, conversationId?: string, limit?: number): Promise<ChangesResponse> {
    const p = new URLSearchParams({ after });
    if (conversationId) p.set("conversation_id", conversationId);
    if (limit != null) p.set("limit", String(limit));
    return this.request(`/changes?${p}`);
  }

  streamUrl({ conversationId, after }: { conversationId?: string; after?: string }): string {
    const p = new URLSearchParams();
    if (conversationId) p.set("conversation_id", conversationId);
    if (after) p.set("after", after);
    const s = p.toString();
    return `${CONSOLE_BASE}/stream${s ? `?${s}` : ""}`;
  }
}

/** Fetches every page of messages (C6.5 `next_after_id`). */
export async function fetchAllMessages(api: ConsoleApi, id: string): Promise<MessagesPage> {
  let page = await api.getMessages(id, 0);
  const items = [...page.items];
  let guard = 0;
  while (page.next_after_id != null && guard++ < 50) {
    page = await api.getMessages(id, page.next_after_id);
    items.push(...page.items);
  }
  return { items, next_after_id: null, cursor: page.cursor };
}

/** Fetches every page of the timeline (C6.6 `next_after_id`). */
export async function fetchAllTimeline(api: ConsoleApi, id: string): Promise<TimelinePage> {
  let page = await api.getTimeline(id, 0);
  const items = [...page.items];
  let guard = 0;
  while (page.next_after_id != null && guard++ < 50) {
    page = await api.getTimeline(id, page.next_after_id);
    items.push(...page.items);
  }
  return { items, next_after_id: null, cursor: page.cursor };
}
