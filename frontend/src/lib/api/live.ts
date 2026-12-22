import type { LiveEvent } from "../types";
import type { ConsoleApi } from "./client";

/**
 * Live updates per CONTRACTS C7.
 *
 * - SSE first (`/api/console/stream`). The browser reconnects by itself after `retry: 3000`
 *   and sends `Last-Event-ID`, which the server prefers over `after`. If the server closes
 *   the stream for good (a non-200 answer), we reconnect ourselves with `after=<last cursor>`.
 * - Fallback (C7.2, F-02 AC2): after 2 failed reconnects within 30 s, close the stream and
 *   poll `/api/console/changes` every 3 s; when `more` is true, call again at once.
 * - Duplicates are expected (look-back re-sends, C7.1 v2.1): `message` and `timeline` rows are
 *   deduped by `(kind, id)` for the life of the feed, across SSE and polling. `conversation`
 *   events are snapshots and always pass (the newest wins).
 */

export const FALLBACK_FAILURES = 2;
export const FALLBACK_WINDOW_MS = 30_000;
export const POLL_INTERVAL_MS = 3_000;
export const RECONNECT_DELAY_MS = 3_000;

export type LiveMode = "off" | "connecting" | "live" | "reconnecting" | "polling";

export interface LiveStatus {
  mode: LiveMode;
  /** The last poll failed (polling mode only); the feed keeps trying. */
  error: boolean;
}

/** The parts of EventSource the feed uses, so tests can drive it. */
export interface EventSourceLike {
  readonly readyState: number;
  onopen: ((ev: unknown) => void) | null;
  onerror: ((ev: unknown) => void) | null;
  addEventListener(type: string, listener: (ev: { data: string; lastEventId?: string }) => void): void;
  close(): void;
}

export interface Timers {
  setTimeout(fn: () => void, ms: number): unknown;
  clearTimeout(handle: unknown): void;
  now(): number;
}

const EVENTSOURCE_CLOSED = 2;

const defaultTimers: Timers = {
  setTimeout: (fn, ms) => setTimeout(fn, ms),
  clearTimeout: (h) => clearTimeout(h as ReturnType<typeof setTimeout>),
  now: () => Date.now(),
};

/** Remembers which `(kind, id)` rows were delivered. Bounded, oldest forgotten first. */
export class EventDeduper {
  private readonly seen = new Set<string>();
  constructor(private readonly max = 5000) {}

  /** True the first time a row is offered; false for a repeat. */
  accept(kind: "message" | "timeline", id: number): boolean {
    const k = `${kind}:${id}`;
    if (this.seen.has(k)) return false;
    this.seen.add(k);
    if (this.seen.size > this.max) {
      const oldest = this.seen.values().next().value;
      if (oldest !== undefined) this.seen.delete(oldest);
    }
    return true;
  }

  /** Marks rows already loaded through the list endpoints, so a look-back re-send is dropped. */
  prime(kind: "message" | "timeline", ids: Iterable<number>): void {
    for (const id of ids) this.accept(kind, id);
  }
}

/**
 * Counts failed reconnects. An error right after a successful open is a drop (the start of a
 * reconnect), not a failure. An error with no open since the previous error is a failed
 * (re)connect. Returns true when `FALLBACK_FAILURES` of them fall within `FALLBACK_WINDOW_MS`.
 */
export class FallbackRule {
  private failures: number[] = [];
  private openedSinceError = false;

  opened(): void {
    this.openedSinceError = true;
  }

  /** Records an error at `now`; true means: give up on SSE and poll. */
  error(now: number): boolean {
    if (this.openedSinceError) {
      this.openedSinceError = false;
      return false;
    }
    this.failures.push(now);
    this.failures = this.failures.filter((t) => now - t <= FALLBACK_WINDOW_MS);
    return this.failures.length >= FALLBACK_FAILURES;
  }
}

export interface LiveFeedOptions {
  api: ConsoleApi;
  /** With an id: message, timeline and conversation events of it. Without: conversation events for all. */
  conversationId?: string;
  /** The `cursor` of the list read this feed follows (C6.1), so nothing is missed in between. */
  cursor: string;
  onEvent: (e: LiveEvent) => void;
  onStatus?: (s: LiveStatus) => void;
  /** Defaults to `new EventSource(url)` when the browser has it; null forces polling. */
  createEventSource?: ((url: string) => EventSourceLike) | null;
  timers?: Timers;
  deduper?: EventDeduper;
}

const KINDS = ["message", "timeline", "conversation"] as const;

export class LiveFeed {
  private cursor: string;
  private es: EventSourceLike | null = null;
  private timer: unknown = null;
  private stopped = false;
  private polling = false;
  private readonly rule = new FallbackRule();
  private readonly timers: Timers;
  readonly deduper: EventDeduper;
  private readonly create: ((url: string) => EventSourceLike) | null;
  private status: LiveStatus = { mode: "off", error: false };

  constructor(private readonly opts: LiveFeedOptions) {
    this.cursor = opts.cursor;
    this.timers = opts.timers ?? defaultTimers;
    this.deduper = opts.deduper ?? new EventDeduper();
    if (opts.createEventSource !== undefined) this.create = opts.createEventSource;
    else if (typeof EventSource !== "undefined") this.create = (url) => new EventSource(url) as unknown as EventSourceLike;
    else this.create = null;
  }

  get currentCursor(): string {
    return this.cursor;
  }

  get currentStatus(): LiveStatus {
    return this.status;
  }

  start(): void {
    this.stopped = false;
    const url = this.opts.api.streamUrl({ conversationId: this.opts.conversationId, after: this.cursor });
    if (url == null) {
      this.setStatus({ mode: "off", error: false });
      return;
    }
    if (!this.create) {
      this.startPolling();
      return;
    }
    this.connect();
  }

  stop(): void {
    this.stopped = true;
    this.es?.close();
    this.es = null;
    if (this.timer != null) this.timers.clearTimeout(this.timer);
    this.timer = null;
    this.setStatus({ mode: "off", error: false });
  }

  private setStatus(s: LiveStatus): void {
    if (s.mode === this.status.mode && s.error === this.status.error) return;
    this.status = s;
    this.opts.onStatus?.(s);
  }

  private connect(): void {
    if (this.stopped || !this.create) return;
    const url = this.opts.api.streamUrl({ conversationId: this.opts.conversationId, after: this.cursor });
    if (url == null) return;
    this.setStatus({ mode: this.status.mode === "reconnecting" ? "reconnecting" : "connecting", error: false });
    const es = this.create(url);
    this.es = es;
    es.onopen = () => {
      if (this.es !== es) return;
      this.rule.opened();
      this.setStatus({ mode: "live", error: false });
    };
    es.onerror = () => {
      if (this.es !== es || this.stopped) return;
      if (this.rule.error(this.timers.now())) {
        es.close();
        this.es = null;
        this.startPolling();
        return;
      }
      this.setStatus({ mode: "reconnecting", error: false });
      if (es.readyState === EVENTSOURCE_CLOSED) {
        // The browser will not retry a closed stream; reconnect from the last cursor ourselves.
        es.close();
        this.es = null;
        this.timer = this.timers.setTimeout(() => {
          this.timer = null;
          this.connect();
        }, RECONNECT_DELAY_MS);
      }
    };
    for (const kind of KINDS) {
      es.addEventListener(kind, (ev) => {
        if (this.es !== es) return;
        let data: unknown;
        try {
          data = JSON.parse(ev.data);
        } catch {
          return;
        }
        const id = ev.lastEventId || this.cursor;
        this.deliver({ event: kind, id, data } as LiveEvent);
      });
    }
  }

  /** Applies dedupe and advances the cursor. Exposed for the polling path and tests. */
  deliver(e: LiveEvent): void {
    if (e.id) this.cursor = e.id;
    if (e.event === "message" || e.event === "timeline") {
      const id = (e.data as { id?: unknown }).id;
      if (typeof id !== "number" || !this.deduper.accept(e.event, id)) return;
    }
    this.opts.onEvent(e);
  }

  private startPolling(): void {
    if (this.stopped || this.polling) return;
    this.polling = true;
    this.setStatus({ mode: "polling", error: false });
    void this.pollOnce();
  }

  private async pollOnce(): Promise<void> {
    if (this.stopped) return;
    let again = false;
    try {
      const res = await this.opts.api.getChanges(this.cursor, this.opts.conversationId);
      if (this.stopped) return;
      for (const item of res.items) this.deliver(item);
      this.cursor = res.cursor;
      again = res.more;
      this.setStatus({ mode: "polling", error: false });
    } catch {
      if (this.stopped) return;
      this.setStatus({ mode: "polling", error: true });
    }
    if (again) {
      void this.pollOnce();
      return;
    }
    this.timer = this.timers.setTimeout(() => {
      this.timer = null;
      void this.pollOnce();
    }, POLL_INTERVAL_MS);
  }
}
