import type { TmsHealthTenant } from "./types";

/** C6.9: "every 15 s or slower is plenty". */
export const TMS_HEALTH_POLL_MS = 30_000;

export const KEY_ROLE_LABEL: Record<TmsHealthTenant["role"], string> = {
  ours: "Our key",
  eval: "Other key",
};

const STATUS_WORD: Record<number, string> = {
  401: "key refused",
  403: "key refused",
  408: "timed out",
  429: "rate limited",
};

/**
 * The last request that failed, or null when none has. It may have been recovered by a retry, so
 * this is history, never the TMS's current state.
 */
export function lastFailedRequest(t: Pick<TmsHealthTenant, "last_error_at" | "last_error_status">): { at: string; what: string } | null {
  if (!t.last_error_at) return null;
  const s = t.last_error_status;
  if (s == null) return { at: t.last_error_at, what: "Network error, no usable answer" };
  const word = STATUS_WORD[s] ?? (s >= 500 ? "server error" : null);
  return { at: t.last_error_at, what: word ? `HTTP ${s}, ${word}` : `HTTP ${s}` };
}

/** End of a `Retry-After` pause still running when the server built the answer (its own clock). */
export function pausedUntil(t: Pick<TmsHealthTenant, "limiter">, generatedAt: string): string | null {
  const until = t.limiter.paused_until;
  return until && Date.parse(until) > Date.parse(generatedAt) ? until : null;
}

type VisibilityDoc = Pick<Document, "visibilityState" | "addEventListener" | "removeEventListener">;

export interface Poller {
  start(): void;
  /** Reads now, unless a read is already running. */
  refresh(): void;
  stop(): void;
}

/**
 * Reads at once, then every `everyMs` (null: only once), one read at a time and only while the
 * tab is visible. A tab that comes back reads when the interval has passed, not on every switch.
 */
export function createVisiblePoller<T>(o: {
  load: () => Promise<T>;
  onData: (value: T) => void;
  onError: (error: unknown) => void;
  everyMs: number | null;
  doc: VisibilityDoc;
}): Poller {
  let timer: ReturnType<typeof setTimeout> | null = null;
  let running = false;
  let stopped = false;
  let lastStart: number | null = null;

  const clear = () => {
    if (timer) clearTimeout(timer);
    timer = null;
  };
  const read = () => {
    if (running || stopped) return;
    clear();
    running = true;
    lastStart = Date.now();
    o.load()
      .then((v) => {
        if (!stopped) o.onData(v);
      })
      .catch((e: unknown) => {
        if (!stopped) o.onError(e);
      })
      .finally(() => {
        running = false;
        schedule();
      });
  };
  const schedule = () => {
    clear();
    if (stopped || running || o.doc.visibilityState === "hidden") return;
    if (lastStart == null) return read();
    if (o.everyMs == null) return;
    const left = lastStart + o.everyMs - Date.now();
    if (left <= 0) read();
    else timer = setTimeout(read, left);
  };

  return {
    start() {
      o.doc.addEventListener("visibilitychange", schedule);
      schedule();
    },
    refresh: read,
    stop() {
      stopped = true;
      clear();
      o.doc.removeEventListener("visibilitychange", schedule);
    },
  };
}
