import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { TmsHealthTable } from "@/components/TmsHealthPanel";
import { C6_9_TMS_HEALTH, C6_9_TMS_HEALTH_EMPTY } from "./api/fixtures";
import { HttpConsoleApi } from "./api/http";
import { TMS_HEALTH_POLL_MS, createVisiblePoller, lastFailedRequest, pausedUntil } from "./tmsHealth";
import type { TmsHealthResponse, TmsHealthTenant } from "./types";

const [ours, evalKey] = C6_9_TMS_HEALTH.tenants as [TmsHealthTenant, TmsHealthTenant];
const text = (html: string) => html.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");
const table = (data: TmsHealthResponse) => text(renderToStaticMarkup(createElement(TmsHealthTable, { data })));

describe("C6.9 client", () => {
  it("GETs /api/console/tms-health with no query and returns the contract body", async () => {
    const fetch = vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify(C6_9_TMS_HEALTH), { status: 200 }));
    expect(await new HttpConsoleApi({ fetch }).getTmsHealth()).toEqual(C6_9_TMS_HEALTH);
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(fetch.mock.calls[0]![0]).toBe("/api/console/tms-health");
    expect(fetch.mock.calls[0]![1]!.method).toBe("GET");
  });
});

describe("last failed request", () => {
  it("names the status, a network error, or none", () => {
    expect(lastFailedRequest(ours)).toEqual({ at: "2026-12-23T05:58:10Z", what: "HTTP 500, server error" });
    expect(lastFailedRequest({ ...ours, last_error_status: null })!.what).toBe("Network error, no usable answer");
    expect(lastFailedRequest(evalKey)).toBeNull();
  });
  it.each([
    [429, "HTTP 429, rate limited"],
    [408, "HTTP 408, timed out"],
    [401, "HTTP 401, key refused"],
    [403, "HTTP 403, key refused"],
    [302, "HTTP 302"],
  ])("%i", (last_error_status, what) => {
    expect(lastFailedRequest({ ...ours, last_error_status })!.what).toBe(what);
  });
  it("a pause that ended before the answer was built is not shown", () => {
    const at = (paused_until: string | null) => pausedUntil({ ...ours, limiter: { ...ours.limiter, paused_until } }, C6_9_TMS_HEALTH.generated_at);
    expect(at("2026-12-23T06:00:30Z")).toBe("2026-12-23T06:00:30Z");
    expect(at("2026-12-23T05:59:30Z")).toBeNull();
    expect(at(null)).toBeNull();
  });
});

describe("table (C6.9 fixture)", () => {
  it("shows requests, 429, 5xx, network errors and retries per key", () => {
    const html = renderToStaticMarkup(createElement(TmsHealthTable, { data: C6_9_TMS_HEALTH }));
    const cells = (tenant: string) => {
      const row = html.split("<tr").find((r) => r.includes(tenant))!;
      return [...row.matchAll(/data-label="([^"]+)"[^>]*>(.*?)<\/td>/g)].map((m) => [m[1], text(m[2]!).trim()]);
    };
    expect(cells(ours.tenant).slice(0, 5)).toEqual([["Requests", "212"], ["Retries", "9"], ["429", "1"], ["5xx", "7"], ["Network", "1"]]);
    expect(cells(evalKey.tenant).slice(0, 5)).toEqual([["Requests", "3"], ["Retries", "0"], ["429", "0"], ["5xx", "0"], ["Network", "0"]]);
  });
  it("says when counting started, and never that the TMS is down", () => {
    const t = table(C6_9_TMS_HEALTH);
    expect(t).toContain("Counted since Wed 23 Dec, 09:30 IST");
    expect(t).toMatch(/restart or deploy sets every number back to 0/);
    expect(t).toMatch(/may have worked on a retry/);
    expect(t).not.toMatch(/\bdown\b|outage|unhealthy|healthy/i);
  });
  it("an empty list means no request yet, not a healthy TMS", () => {
    expect(table(C6_9_TMS_HEALTH_EMPTY)).toMatch(/No TMS request since the server started/);
  });
});

describe("poller", () => {
  function setup(load: () => Promise<number> = async () => 1) {
    vi.useFakeTimers();
    const target = new EventTarget();
    const doc = Object.assign(target, { visibilityState: "visible" as DocumentVisibilityState });
    const spy = vi.fn(load);
    const onData = vi.fn();
    const onError = vi.fn();
    const p = createVisiblePoller({ load: spy, onData, onError, everyMs: TMS_HEALTH_POLL_MS, doc });
    const show = (v: DocumentVisibilityState) => {
      doc.visibilityState = v;
      target.dispatchEvent(new Event("visibilitychange"));
    };
    return { p, spy, onData, onError, show, tick: (ms: number) => vi.advanceTimersByTimeAsync(ms) };
  }

  it("waits 15 s or more between reads", async () => {
    expect(TMS_HEALTH_POLL_MS).toBeGreaterThanOrEqual(15_000);
    const { p, spy, onData, tick } = setup();
    p.start();
    await tick(TMS_HEALTH_POLL_MS - 1);
    expect(spy).toHaveBeenCalledTimes(1);
    await tick(1);
    expect(spy).toHaveBeenCalledTimes(2);
    expect(onData).toHaveBeenCalledTimes(2);
    p.stop();
  });
  it("does not read in a hidden tab, and switching tabs does not speed it up", async () => {
    const { p, spy, show, tick } = setup();
    p.start();
    await tick(0);
    show("hidden");
    await tick(10 * TMS_HEALTH_POLL_MS);
    expect(spy).toHaveBeenCalledTimes(1);
    show("visible");
    await tick(0);
    expect(spy).toHaveBeenCalledTimes(2);
    for (let i = 0; i < 5; i++) {
      show("hidden");
      show("visible");
      await tick(100);
    }
    expect(spy).toHaveBeenCalledTimes(2);
    await tick(TMS_HEALTH_POLL_MS);
    expect(spy).toHaveBeenCalledTimes(3);
    p.stop();
  });
  it("reports a failure and keeps polling; nothing after stop", async () => {
    let n = 0;
    const { p, spy, onData, onError, tick } = setup(async () => {
      if (n++ === 0) throw new Error("no answer");
      return 2;
    });
    p.start();
    await tick(0);
    expect(onError).toHaveBeenCalledTimes(1);
    await tick(TMS_HEALTH_POLL_MS);
    expect(onData).toHaveBeenCalledWith(2);
    p.refresh();
    p.stop();
    await tick(5 * TMS_HEALTH_POLL_MS);
    expect(onData).toHaveBeenCalledTimes(1);
    expect(spy).toHaveBeenCalledTimes(3);
  });
});
