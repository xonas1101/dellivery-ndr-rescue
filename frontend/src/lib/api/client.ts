import type { ConversationDetail, ConversationSummary, InboxFilters } from "../types";

/**
 * What the console needs from the backend. F-01 ships a mock implementation; F-02 adds an
 * HTTP implementation against the C6 endpoints (B-09) plus the C7 SSE stream, behind this
 * same interface, so components never import fetch or fixtures directly.
 *
 * Methods are intentionally few. Takeover, hand-back and ops send (F-03) and the demo
 * endpoints (F-04) are added only once C6/C8 publish them.
 */
export interface ConsoleApi {
  /** Clock used for SLA timers. The mock freezes it so fixtures stay meaningful. */
  now(): number;
  listConversations(filters?: InboxFilters): Promise<ConversationSummary[]>;
  /** `null` when the id is unknown (the real API answers 404). */
  getConversation(id: string): Promise<ConversationDetail | null>;
}

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number | null,
    readonly code: string | null = null,
  ) {
    super(message);
    this.name = "ApiError";
  }
}
