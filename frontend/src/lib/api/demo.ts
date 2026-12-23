import type {
  ChaosResponse,
  DemoConfig,
  DemoCreateRequest,
  DemoCreateResponse,
  DemoTurnRequest,
  DemoTurnResponse,
  RemindResponse,
  SlotOptionsResponse,
} from "../types";
import { ApiError, type ApiErrorExtras } from "./client";
import { errorFromResponse, errorMessage } from "./http";

/** Base path of the demo API (C8). Same origin, behind the same Basic auth as the console. */
export const DEMO_BASE = "/api/demo";

/** C8.3: the server cuts `text` to this many characters. */
export const DEMO_TEXT_MAX = 4000;

/**
 * What the customer chat and the demo panel need from C8. Two implementations: `HttpDemoApi`
 * (same-origin fetch) and `MockDemoApi` (`?mock=1`, simulates C8 on the mock console data).
 */
export interface DemoApi {
  readonly mode: "http" | "mock";
  /** C8.1 */
  getConfig(): Promise<DemoConfig>;
  /** C8.2 */
  createNdr(req: DemoCreateRequest): Promise<DemoCreateResponse>;
  /** C8.3. Build the body with `buildSendPayload`, the one send path (F-06 voice reuses it). */
  playTurn(conversationId: string, body: DemoTurnRequest): Promise<DemoTurnResponse>;
  /** C8.4 */
  getSlotOptions(conversationId: string): Promise<SlotOptionsResponse>;
  /** C8.5 GET */
  getChaos(): Promise<ChaosResponse>;
  /** C8.5 POST */
  setChaos(rate: number): Promise<ChaosResponse>;
  /** C8.6, body `{}`. */
  remind(conversationId: string): Promise<RemindResponse>;
}

/**
 * The single customer-send payload builder (chips, typed text, and later F-06 voice).
 * C8.3: `text` needs one non-space character; the server cuts it to 4,000 characters, and we
 * cut it the same way so the bubble shows what is stored. Returns null when there is nothing to send.
 */
export function buildSendPayload(text: string): DemoTurnRequest | null {
  if (typeof text !== "string" || !text.trim()) return null;
  return { text: text.length > DEMO_TEXT_MAX ? text.slice(0, DEMO_TEXT_MAX) : text };
}

/** Plain-language text for C8 errors. Never echoes input. Falls back to the C6.2 wording. */
export function demoErrorMessage(status: number | null, code: string | null, retryAfter: number | null, extras: ApiErrorExtras = {}): string {
  const wait = retryAfter != null ? ` Try again in ${Math.max(1, Math.ceil(retryAfter))} s.` : " Try again shortly.";
  switch (code) {
    case "Not Found":
      return "Demo mode is off on this server (ENABLE_DEMO is not set).";
    case "demo_not_configured":
      return "The demo is not configured on this server: the sandbox key is not set.";
    case "conversation_not_found":
      return "This is not a demo conversation, or it no longer exists. Create a new demo NDR.";
    case "invalid_request":
      return "The server did not accept the request. Check the reason, language and name (letters and spaces, up to 40).";
    case "demo_rate_limited":
      return `The server is pacing the demo to protect the sandbox key.${wait}`;
    case "tms_unavailable":
      return `The demo could not set up a shipment with the sandbox TMS, so no chat was started.${wait} If it keeps failing, look at “Our key” on the Metrics page.`;
    case "conversation_busy":
      return `The conversation is busy with another turn.${wait}`;
    case "reminder_already_sent":
      return "This conversation already had its follow-up. The server sends at most one.";
    case "reminder_not_sent":
      return "The server did not send a follow-up: the conversation is resolved, closed, taken over or opted out, or the customer spoke last. Nothing changed.";
    case "not_available":
      return "Follow-up is not available on this server yet (the orchestrator part is not merged). Nothing changed.";
    default:
      return errorMessage(status, code, extras);
  }
}

type FetchLike = (input: string, init?: RequestInit) => Promise<Response>;

export class HttpDemoApi implements DemoApi {
  readonly mode = "http" as const;
  private readonly fetchImpl: FetchLike;

  constructor(opts: { fetch?: FetchLike } = {}) {
    this.fetchImpl = opts.fetch ?? ((input, init) => fetch(input, init));
  }

  /**
   * Same-origin, relative; credentials are the browser's cached Basic auth (C6.0). Every POST
   * carries `Content-Type: application/json` and `X-Console: 1` (C6.1 CSRF) and a JSON object body.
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
      res = await this.fetchImpl(`${DEMO_BASE}${path}`, req);
    } catch {
      throw new ApiError(demoErrorMessage(null, null, null), null, "network_error");
    }
    if (!res.ok) {
      const e = await errorFromResponse(res);
      throw new ApiError(demoErrorMessage(e.status, e.code, e.retryAfter, e.extras), e.status, e.code, e.extras, e.retryAfter);
    }
    try {
      return (await res.json()) as T;
    } catch {
      throw new ApiError("The demo API sent a response the console cannot read.", res.status, "bad_response");
    }
  }

  getConfig(): Promise<DemoConfig> {
    return this.request("/config");
  }

  createNdr(req: DemoCreateRequest): Promise<DemoCreateResponse> {
    const body: DemoCreateRequest = { reason_code: req.reason_code, language: req.language };
    const name = req.customer_name?.trim();
    if (name) body.customer_name = name;
    return this.request("/ndrs", { method: "POST", body });
  }

  playTurn(conversationId: string, body: DemoTurnRequest): Promise<DemoTurnResponse> {
    return this.request(`/conversations/${encodeURIComponent(conversationId)}/messages`, { method: "POST", body: { text: body.text } });
  }

  getSlotOptions(conversationId: string): Promise<SlotOptionsResponse> {
    return this.request(`/conversations/${encodeURIComponent(conversationId)}/slot-options`);
  }

  getChaos(): Promise<ChaosResponse> {
    return this.request("/chaos");
  }

  setChaos(rate: number): Promise<ChaosResponse> {
    return this.request("/chaos", { method: "POST", body: { lost_response_rate: rate } });
  }

  remind(conversationId: string): Promise<RemindResponse> {
    return this.request(`/conversations/${encodeURIComponent(conversationId)}/remind`, { method: "POST", body: {} });
  }
}
