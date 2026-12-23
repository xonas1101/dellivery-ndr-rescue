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

/**
 * What the console needs from the backend (CONTRACTS C6, C7). Two implementations:
 * `HttpConsoleApi` (same-origin fetch against /api/console) and `MockConsoleApi` (fixtures,
 * for the design page, tests and `?mock=1`). Components never import fetch or fixtures.
 *
 * Takeover, hand-back and ops send are wired here; their UI flows belong to F-03.
 */
export interface ConsoleApi {
  readonly mode: "http" | "mock";
  /** Clock for SLA countdowns. The mock freezes it so fixtures stay meaningful. */
  now(): number;
  /** C6.3 */
  listConversations(query?: InboxQuery): Promise<InboxPage>;
  /** C6.4. Throws ApiError 404 `conversation_not_found` for an unknown id. */
  getConversation(id: string): Promise<ConversationDetail>;
  /** C6.5 GET, one page. */
  getMessages(id: string, afterId?: number, limit?: number): Promise<MessagesPage>;
  /** C6.6, one page. */
  getTimeline(id: string, afterId?: number, limit?: number): Promise<TimelinePage>;
  /** C6.7, body `{}`. */
  takeover(id: string): Promise<ControlResponse>;
  /** C6.7, body `{}`. */
  handBack(id: string): Promise<ControlResponse>;
  /** C6.5 POST. */
  sendOpsMessage(id: string, text: string): Promise<OpsSendResponse>;
  /** C6.8 */
  getMetrics(query?: MetricsQuery): Promise<MetricsResponse>;
  /** C6.9 */
  getTmsHealth(): Promise<TmsHealthResponse>;
  /** C7.2 */
  getChanges(after: string, conversationId?: string, limit?: number): Promise<ChangesResponse>;
  /**
   * C7.1 stream URL (same origin, relative). `null` means this client has no stream
   * (the mock), and live updates are off.
   */
  streamUrl(opts: { conversationId?: string; after?: string }): string | null;
}

/** C6.2 error codes the console knows about. Unknown codes are kept as strings. */
export type ApiErrorCode =
  | "invalid_filter"
  | "unauthorized"
  | "csrf_rejected"
  | "conversation_not_found"
  | "Not Found"
  | "eval_conversation_read_only"
  | "conversation_closed"
  | "opted_out"
  | "not_taken_over"
  | "taken_over_by_other"
  | "invalid_request"
  | "promise_blocked"
  | "too_many_auth_failures"
  | "internal_error"
  | "conversation_busy"
  | "console_auth_not_configured"
  | "network_error"
  | "bad_response";

/** Extra keys C6.2 lists for some errors. */
export interface ApiErrorExtras {
  param?: string;
  reasons?: string[];
  taken_over_by?: string;
  error_id?: string;
}

export class ApiError extends Error {
  constructor(
    message: string,
    /** HTTP status, or null when no response arrived. */
    readonly status: number | null,
    /** C6.2 `detail`, or a client-side code (`network_error`, `bad_response`). */
    readonly code: ApiErrorCode | string | null = null,
    readonly extras: ApiErrorExtras = {},
    /** Seconds from a `Retry-After` header (429, 503), when present. */
    readonly retryAfter: number | null = null,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

/** Refused before anything was stored, although the status is 503 (C6.2). */
const REFUSED_503 = new Set<string | null>(["conversation_busy", "console_auth_not_configured"]);

/**
 * True when a message may be stored although its request failed: no answer, an answer we cannot
 * read, or a 5xx that is not a refusal. The one rule for the customer chat and the ops composer.
 */
export function isUncertain(e: ApiError): boolean {
  if (REFUSED_503.has(e.code)) return false;
  return e.status == null || e.status >= 500 || e.code === "bad_response";
}
