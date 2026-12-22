import { applyFilters, queueOrder } from "../filters";
import { MOCK_CONVERSATIONS, MOCK_NOW } from "../mock/data";
import type { ConversationDetail, ConversationSummary, InboxFilters } from "../types";
import { ApiError, type ConsoleApi } from "./client";

export interface MockOptions {
  /** Simulated network latency in ms (0 in tests). */
  latencyMs?: number;
  /** Make every call fail, to exercise error states. */
  fail?: boolean;
  data?: readonly ConversationDetail[];
  now?: number;
}

const wait = (ms: number) => (ms > 0 ? new Promise((r) => setTimeout(r, ms)) : Promise.resolve());

export class MockConsoleApi implements ConsoleApi {
  private readonly latency: number;
  private readonly fail: boolean;
  private readonly data: readonly ConversationDetail[];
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

  async listConversations(filters: InboxFilters = {}): Promise<ConversationSummary[]> {
    await wait(this.latency);
    if (this.fail) throw new ApiError("The console API did not respond.", 503);
    const all = this.data.map((d) => d.summary);
    return queueOrder(applyFilters(all, filters, this.clock), this.clock);
  }

  async getConversation(id: string): Promise<ConversationDetail | null> {
    await wait(this.latency);
    if (this.fail) throw new ApiError("The console API did not respond.", 503);
    return this.data.find((d) => d.summary.id === id) ?? null;
  }
}
