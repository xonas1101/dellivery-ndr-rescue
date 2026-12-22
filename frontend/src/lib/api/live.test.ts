import { describe, expect, it } from "vitest";
import type { ChangesResponse, LiveEvent } from "../types";
import type { ConsoleApi } from "./client";
import { C7_1_FRAME, C7_2_CHANGES } from "./fixtures";
import { EventDeduper, FallbackRule, LiveFeed, POLL_INTERVAL_MS, type EventSourceLike, type LiveStatus, type Timers } from "./live";
import { MockConsoleApi } from "./mock";
import { HttpConsoleApi } from "./http";

class FakeES implements EventSourceLike {
  readyState = 0;
  onopen: ((ev: unknown) => void) | null = null;
  onerror: ((ev: unknown) => void) | null = null;
  closed = false;
  listeners = new Map<string, ((ev: { data: string; lastEventId?: string }) => void)[]>();
  constructor(readonly url: string) {}
  addEventListener(type: string, fn: (ev: { data: string; lastEventId?: string }) => void) {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), fn]);
  }
  close() {
    this.closed = true;
    this.readyState = 2;
  }
  open() {
    this.readyState = 1;
    this.onopen?.({});
  }
  /** A drop the browser will retry (readyState CONNECTING). */
  drop() {
    this.readyState = 0;
    this.onerror?.({});
  }
  /** A non-200 answer: the browser gives up (readyState CLOSED). */
  refuse() {
    this.readyState = 2;
    this.onerror?.({});
  }
  emit(type: string, data: unknown, lastEventId: string) {
    for (const fn of this.listeners.get(type) ?? []) fn({ data: JSON.stringify(data), lastEventId });
  }
}

class FakeTimers implements Timers {
  t = 0;
  queue: { at: number; fn: () => void; id: number }[] = [];
  private seq = 0;
  setTimeout(fn: () => void, ms: number) {
    const id = ++this.seq;
    this.queue.push({ at: this.t + ms, fn, id });
    return id;
  }
  clearTimeout(h: unknown) {
    this.queue = this.queue.filter((q) => q.id !== h);
  }
  now() {
    return this.t;
  }
  async advance(ms: number) {
    const end = this.t + ms;
    for (;;) {
      this.queue.sort((a, b) => a.at - b.at);
      const next = this.queue[0];
      if (!next || next.at > end) break;
      this.queue.shift();
      this.t = next.at;
      next.fn();
      await flush();
    }
    this.t = end;
  }
}

const flush = () => new Promise((r) => setTimeout(r, 0));

function setup(opts: { changes?: (after: string) => Promise<ChangesResponse>; conversationId?: string } = {}) {
  const timers = new FakeTimers();
  const sources: FakeES[] = [];
  const events: LiveEvent[] = [];
  const statuses: LiveStatus[] = [];
  const changeCalls: string[] = [];
  const http = new HttpConsoleApi({ fetch: () => Promise.reject(new Error("no network in tests")) });
  const api: ConsoleApi = Object.assign(Object.create(Object.getPrototypeOf(http)), http, {
    getChanges: async (after: string) => {
      changeCalls.push(after);
      return opts.changes ? opts.changes(after) : { items: [], cursor: after, more: false };
    },
  });
  const feed = new LiveFeed({
    api,
    conversationId: opts.conversationId,
    cursor: "m120-e340",
    onEvent: (e) => events.push(e),
    onStatus: (s) => statuses.push(s),
    createEventSource: (url) => {
      const es = new FakeES(url);
      sources.push(es);
      return es;
    },
    timers,
  });
  return { feed, timers, sources, events, statuses, changeCalls };
}

const msg = (id: number) => ({ id, conversation_id: "c1", role: "customer", text: "haan", language: "hinglish", created_at: "2026-12-23T04:26:00Z", author: null });

describe("EventDeduper", () => {
  it("accepts a (kind, id) once; message and timeline ids are separate spaces", () => {
    const d = new EventDeduper();
    expect(d.accept("message", 1)).toBe(true);
    expect(d.accept("message", 1)).toBe(false);
    expect(d.accept("timeline", 1)).toBe(true);
  });
  it("prime marks rows loaded through the list endpoints", () => {
    const d = new EventDeduper();
    d.prime("message", [118, 119]);
    expect(d.accept("message", 119)).toBe(false);
    expect(d.accept("message", 121)).toBe(true);
  });
  it("is bounded and forgets the oldest first", () => {
    const d = new EventDeduper(2);
    d.accept("message", 1);
    d.accept("message", 2);
    d.accept("message", 3);
    expect(d.accept("message", 1)).toBe(true);
    expect(d.accept("message", 3)).toBe(false);
  });
});

describe("FallbackRule: 2 failed reconnects within 30 s", () => {
  it("a drop after a good connection is not a failure", () => {
    const r = new FallbackRule();
    r.opened();
    expect(r.error(0)).toBe(false); // drop
    expect(r.error(3_000)).toBe(false); // 1st failed reconnect
    expect(r.error(6_000)).toBe(true); // 2nd failed reconnect
  });
  it("failures further apart than 30 s do not add up", () => {
    const r = new FallbackRule();
    expect(r.error(0)).toBe(false);
    expect(r.error(31_000)).toBe(false);
    expect(r.error(40_000)).toBe(true);
  });
  it("a successful reconnect in between resets the run", () => {
    const r = new FallbackRule();
    expect(r.error(0)).toBe(false);
    r.opened();
    expect(r.error(5_000)).toBe(false); // a drop again, not a failure
    expect(r.error(8_000)).toBe(true); // ...but the earlier failure is still within 30 s
  });
});

describe("LiveFeed over SSE", () => {
  it("opens the stream with after=<cursor> and the conversation id", () => {
    const { feed, sources } = setup({ conversationId: "c1" });
    feed.start();
    expect(sources[0]!.url).toBe("/api/console/stream?conversation_id=c1&after=m120-e340");
  });

  it("delivers the C7.1 example frame and advances the cursor to its id", () => {
    const { feed, sources, events } = setup();
    feed.start();
    sources[0]!.open();
    const data = JSON.parse(C7_1_FRAME.split("\n").find((l) => l.startsWith("data: "))!.slice(6));
    sources[0]!.emit("message", data, "m121-e340");
    expect(events).toEqual([{ event: "message", id: "m121-e340", data }]);
    expect(feed.currentCursor).toBe("m121-e340");
  });

  it("dedupes message/timeline repeats by (kind, id) but passes every conversation snapshot", () => {
    const { feed, sources, events } = setup();
    feed.start();
    const es = sources[0]!;
    es.open();
    es.emit("message", msg(121), "m121-e340");
    es.emit("message", msg(121), "m121-e340"); // look-back re-send
    es.emit("timeline", { id: 341, type: "intent", category: "understanding", conversation_id: "c1", created_at: "x", detail: {} }, "m121-e341");
    es.emit("timeline", { id: 341, type: "intent", category: "understanding", conversation_id: "c1", created_at: "x", detail: {} }, "m121-e341");
    es.emit("conversation", { id: "c1", state: "COLLECTING" }, "m121-e341");
    es.emit("conversation", { id: "c1", state: "AWAITING_CONFIRMATION" }, "m121-e341");
    expect(events.map((e) => e.event)).toEqual(["message", "timeline", "conversation", "conversation"]);
  });

  it("ignores frames that are not JSON", () => {
    const { feed, sources, events } = setup();
    feed.start();
    for (const fn of sources[0]!.listeners.get("message")!) fn({ data: "not json", lastEventId: "m1-e1" });
    expect(events).toHaveLength(0);
  });

  it("lets the browser retry a dropped stream (no new EventSource) and reports reconnecting", () => {
    const { feed, sources, statuses } = setup();
    feed.start();
    sources[0]!.open();
    sources[0]!.drop();
    expect(sources).toHaveLength(1);
    expect(statuses.at(-1)).toEqual({ mode: "reconnecting", error: false });
    sources[0]!.open();
    expect(statuses.at(-1)).toEqual({ mode: "live", error: false });
  });

  it("reconnects itself from the last cursor when the server closes the stream", async () => {
    const { feed, sources, timers } = setup();
    feed.start();
    sources[0]!.open();
    sources[0]!.emit("message", msg(121), "m121-e340");
    sources[0]!.refuse(); // drop after open: not counted as a failure
    await timers.advance(3_000);
    expect(sources).toHaveLength(2);
    expect(sources[1]!.url).toBe("/api/console/stream?after=m121-e340");
    expect(sources[0]!.closed).toBe(true);
  });

  it("falls back to polling /changes every 3 s after 2 failed reconnects within 30 s", async () => {
    const { feed, sources, timers, statuses, changeCalls } = setup();
    feed.start();
    sources[0]!.open();
    sources[0]!.drop(); // drop
    await timers.advance(3_000);
    sources[0]!.drop(); // failed reconnect 1
    expect(statuses.at(-1)?.mode).toBe("reconnecting");
    await timers.advance(3_000);
    sources[0]!.drop(); // failed reconnect 2
    await flush();
    expect(sources[0]!.closed).toBe(true);
    expect(statuses.at(-1)).toEqual({ mode: "polling", error: false });
    expect(changeCalls).toEqual(["m120-e340"]);
    await timers.advance(POLL_INTERVAL_MS);
    expect(changeCalls).toHaveLength(2);
    await timers.advance(POLL_INTERVAL_MS);
    expect(changeCalls).toHaveLength(3);
    expect(sources).toHaveLength(1); // no new stream while polling
  });

  it("never-opening streams fall back after the second failure", async () => {
    const { feed, sources, statuses } = setup();
    feed.start();
    sources[0]!.drop();
    expect(statuses.at(-1)?.mode).toBe("reconnecting");
    sources[0]!.drop();
    await flush();
    expect(statuses.at(-1)?.mode).toBe("polling");
  });

  it("stop closes everything and no timer fires afterwards", async () => {
    const { feed, sources, timers, changeCalls } = setup();
    feed.start();
    sources[0]!.drop();
    sources[0]!.drop();
    await flush();
    feed.stop();
    await timers.advance(30_000);
    expect(changeCalls).toHaveLength(1);
    expect(feed.currentStatus.mode).toBe("off");
  });
});

describe("LiveFeed polling", () => {
  it("uses each response's cursor, calls again at once while more is true, and dedupes across calls", async () => {
    const pages: ChangesResponse[] = [
      { items: [{ event: "message", id: "m121-e340", data: msg(121) as never }], cursor: "m121-e340", more: true },
      { items: [{ event: "message", id: "m121-e340", data: msg(121) as never }, { event: "message", id: "m122-e340", data: msg(122) as never }], cursor: "m122-e340", more: false },
      { items: [{ event: "message", id: "m122-e340", data: msg(122) as never }], cursor: "m122-e340", more: false },
    ];
    let i = 0;
    const { feed, sources, timers, events, changeCalls } = setup({ changes: async () => pages[Math.min(i++, pages.length - 1)]! });
    feed.start();
    sources[0]!.drop();
    sources[0]!.drop();
    await flush();
    await flush();
    expect(changeCalls).toEqual(["m120-e340", "m121-e340"]);
    await timers.advance(POLL_INTERVAL_MS);
    expect(changeCalls).toEqual(["m120-e340", "m121-e340", "m122-e340"]);
    expect(events.map((e) => (e.data as { id: number }).id)).toEqual([121, 122]);
  });

  it("delivers the verbatim C7.2 example", async () => {
    const { feed, sources, events } = setup({ changes: async () => C7_2_CHANGES });
    feed.start();
    sources[0]!.drop();
    sources[0]!.drop();
    await flush();
    expect(events).toEqual(C7_2_CHANGES.items);
    expect(feed.currentCursor).toBe("m121-e340");
  });

  it("keeps polling after an error and flags it", async () => {
    let fail = true;
    const { feed, sources, timers, statuses } = setup({
      changes: async (after) => {
        if (fail) throw new Error("down");
        return { items: [], cursor: after, more: false };
      },
    });
    feed.start();
    sources[0]!.drop();
    sources[0]!.drop();
    await flush();
    expect(statuses.at(-1)).toEqual({ mode: "polling", error: true });
    fail = false;
    await timers.advance(POLL_INTERVAL_MS);
    expect(statuses.at(-1)).toEqual({ mode: "polling", error: false });
  });

  it("polls straight away when the browser has no EventSource", async () => {
    const timers = new FakeTimers();
    const calls: string[] = [];
    const http = new HttpConsoleApi({ fetch: () => Promise.reject(new Error("x")) });
    const api = Object.assign(Object.create(Object.getPrototypeOf(http)), http, {
      getChanges: async (after: string) => {
        calls.push(after);
        return { items: [], cursor: after, more: false };
      },
    }) as ConsoleApi;
    const feed = new LiveFeed({ api, cursor: "m1-e1", onEvent: () => undefined, createEventSource: null, timers });
    feed.start();
    await flush();
    expect(calls).toEqual(["m1-e1"]);
    expect(feed.currentStatus.mode).toBe("polling");
    feed.stop();
  });
});

describe("LiveFeed with the mock client", () => {
  it("is off: the mock has no stream", () => {
    const feed = new LiveFeed({ api: new MockConsoleApi(), cursor: "m1-e1", onEvent: () => undefined, createEventSource: () => new FakeES("x") });
    feed.start();
    expect(feed.currentStatus.mode).toBe("off");
  });
});
