import { describe, expect, it } from "vitest";
import { ApiError } from "./client";
import * as F from "./fixtures";
import { HttpConsoleApi, errorFromResponse, fetchAllMessages, inboxQueryString } from "./http";

interface Call {
  url: string;
  init: RequestInit;
}

function fakeFetch(respond: (url: string, init: RequestInit) => Response | Promise<Response>) {
  const calls: Call[] = [];
  const fn = async (url: string, init: RequestInit = {}) => {
    calls.push({ url, init });
    return respond(url, init);
  };
  return { fn, calls };
}

const json = (body: unknown, status = 200, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", ...headers } });

const headersOf = (c: Call) => c.init.headers as Record<string, string>;

describe("HttpConsoleApi requests", () => {
  it("uses relative same-origin URLs and the browser's own credentials, holding none itself", async () => {
    const { fn, calls } = fakeFetch(() => json(F.C6_3_INBOX));
    const api = new HttpConsoleApi({ fetch: fn });
    await api.listConversations();
    expect(calls[0]!.url).toBe("/api/console/conversations");
    expect(calls[0]!.init.credentials).toBe("same-origin");
    expect(headersOf(calls[0]!).Authorization).toBeUndefined();
    expect(calls[0]!.url).not.toMatch(/@|password|user=/i);
  });

  it("GETs send no CSRF headers and no body", async () => {
    const { fn, calls } = fakeFetch(() => json(F.C6_4_DETAIL));
    await new HttpConsoleApi({ fetch: fn }).getConversation(F.C6_4_DETAIL.id);
    expect(calls[0]!.init.method).toBe("GET");
    expect(calls[0]!.init.body).toBeUndefined();
    expect(headersOf(calls[0]!)["X-Console"]).toBeUndefined();
  });

  it("takeover and hand-back POST the JSON body {} with Content-Type and X-Console: 1 (C6.1)", async () => {
    const { fn, calls } = fakeFetch(() => json(F.C6_7_CONTROL));
    const api = new HttpConsoleApi({ fetch: fn });
    const id = F.C6_7_CONTROL.id;
    expect(await api.takeover(id)).toEqual(F.C6_7_CONTROL);
    await api.handBack(id);
    expect(calls.map((c) => c.url)).toEqual([`/api/console/conversations/${id}/takeover`, `/api/console/conversations/${id}/hand-back`]);
    for (const c of calls) {
      expect(c.init.method).toBe("POST");
      expect(c.init.body).toBe("{}");
      expect(headersOf(c)["Content-Type"]).toBe("application/json");
      expect(headersOf(c)["X-Console"]).toBe("1");
      expect(c.init.credentials).toBe("same-origin");
    }
  });

  it("ops send POSTs {text} with the CSRF headers and returns the C6.5 201 body", async () => {
    const { fn, calls } = fakeFetch(() => json(F.C6_5_SEND, 201));
    const r = await new HttpConsoleApi({ fetch: fn }).sendOpsMessage("abc", "Hamari team aapka message dekh rahi hai.");
    expect(r).toEqual(F.C6_5_SEND);
    expect(JSON.parse(calls[0]!.init.body as string)).toEqual({ text: "Hamari team aapka message dekh rahi hai." });
    expect(headersOf(calls[0]!)["X-Console"]).toBe("1");
  });

  it("encodes ids into the path", async () => {
    const { fn, calls } = fakeFetch(() => json(F.C6_5_MESSAGES));
    await new HttpConsoleApi({ fetch: fn }).getMessages("a/b?c", 5, 100);
    expect(calls[0]!.url).toBe("/api/console/conversations/a%2Fb%3Fc/messages?after_id=5&limit=100");
  });

  it("builds C6.3 query strings: comma lists, booleans, sort and paging", () => {
    expect(inboxQueryString({})).toBe("");
    const qs = inboxQueryString({
      state: ["HANDOFF", "COLLECTING"],
      outcome: ["none", "handoff"],
      language: ["hi"],
      needs_human: true,
      sla_breach: false,
      awb: "DLV",
      sort: "cod_and_rto_cost_at_risk_inr",
      order: "desc",
      page: 2,
      per_page: 50,
    });
    const p = new URLSearchParams(qs.slice(1));
    expect(p.get("state")).toBe("HANDOFF,COLLECTING");
    expect(p.get("outcome")).toBe("none,handoff");
    expect(p.get("needs_human")).toBe("true");
    expect(p.get("sla_breach")).toBe("false");
    expect(p.get("sort")).toBe("cod_and_rto_cost_at_risk_inr");
    expect(p.get("page")).toBe("2");
    expect(p.get("reason")).toBeNull();
  });

  it("stream and changes URLs carry only the cursor and conversation id", async () => {
    const { fn, calls } = fakeFetch(() => json(F.C7_2_CHANGES));
    const api = new HttpConsoleApi({ fetch: fn });
    expect(api.streamUrl({})).toBe("/api/console/stream");
    expect(api.streamUrl({ conversationId: "c1", after: "m120-e340" })).toBe("/api/console/stream?conversation_id=c1&after=m120-e340");
    expect(await api.getChanges("m120-e340", "c1")).toEqual(F.C7_2_CHANGES);
    expect(calls[0]!.url).toBe("/api/console/changes?after=m120-e340&conversation_id=c1");
  });

  it("parses every verbatim C6 example unchanged", async () => {
    const bodies: Record<string, unknown> = {
      "/api/console/conversations": F.C6_3_INBOX,
      [`/api/console/conversations/${F.C6_4_DETAIL.id}`]: F.C6_4_DETAIL,
      [`/api/console/conversations/${F.C6_4_DETAIL.id}/messages?after_id=0`]: F.C6_5_MESSAGES,
      [`/api/console/conversations/${F.C6_4_DETAIL.id}/timeline?after_id=0`]: F.C6_6_TIMELINE,
      "/api/console/metrics": F.C6_8_METRICS,
    };
    const { fn } = fakeFetch((url) => json(bodies[url] ?? { detail: "Not Found" }, bodies[url] ? 200 : 404));
    const api = new HttpConsoleApi({ fetch: fn });
    expect(await api.listConversations()).toEqual(F.C6_3_INBOX);
    expect(await api.getConversation(F.C6_4_DETAIL.id)).toEqual(F.C6_4_DETAIL);
    expect(await api.getMessages(F.C6_4_DETAIL.id)).toEqual(F.C6_5_MESSAGES);
    expect(await api.getTimeline(F.C6_4_DETAIL.id)).toEqual(F.C6_6_TIMELINE);
    expect(await api.getMetrics()).toEqual(F.C6_8_METRICS);
  });

  it("follows next_after_id until the last page", async () => {
    const { fn, calls } = fakeFetch((url) =>
      url.includes("after_id=0")
        ? json({ items: F.C6_5_MESSAGES.items.slice(0, 2), next_after_id: 119, cursor: "m119-e340" })
        : json({ items: F.C6_5_MESSAGES.items.slice(2), next_after_id: null, cursor: "m120-e340" }),
    );
    const all = await fetchAllMessages(new HttpConsoleApi({ fetch: fn }), "x");
    expect(all.items.map((m) => m.id)).toEqual([118, 119, 120]);
    expect(all.cursor).toBe("m120-e340");
    expect(calls[1]!.url).toContain("after_id=119");
  });
});

describe("C6.2 error mapping", () => {
  const api = (res: () => Response) => new HttpConsoleApi({ fetch: fakeFetch(res).fn });
  const fail = async (p: Promise<unknown>) => {
    try {
      await p;
    } catch (e) {
      return e as ApiError;
    }
    throw new Error("expected a rejection");
  };

  it("keeps the code and the extra keys (promise_blocked reasons)", async () => {
    const e = await fail(api(() => json(F.C6_2_PROMISE_BLOCKED, 422)).sendOpsMessage("x", "you get 50 percent off today"));
    expect(e).toBeInstanceOf(ApiError);
    expect(e).toMatchObject({ status: 422, code: "promise_blocked", extras: { reasons: ["discount"] } });
    expect(e.message).not.toContain("50 percent");
  });

  it.each([
    [400, { detail: "invalid_filter", param: "sort" }, { code: "invalid_filter", extras: { param: "sort" } }],
    [401, { detail: "unauthorized" }, { code: "unauthorized" }],
    [403, { detail: "csrf_rejected" }, { code: "csrf_rejected" }],
    [404, { detail: "conversation_not_found" }, { code: "conversation_not_found" }],
    [404, { detail: "Not Found" }, { code: "Not Found" }],
    [409, { detail: "taken_over_by_other", taken_over_by: "fatima" }, { code: "taken_over_by_other", extras: { taken_over_by: "fatima" } }],
    [409, { detail: "eval_conversation_read_only" }, { code: "eval_conversation_read_only" }],
    [409, { detail: "opted_out" }, { code: "opted_out" }],
    [409, { detail: "not_taken_over" }, { code: "not_taken_over" }],
    [409, { detail: "conversation_closed" }, { code: "conversation_closed" }],
    [422, { detail: "invalid_request" }, { code: "invalid_request" }],
    [500, { detail: "internal_error", error_id: "0123456789ab" }, { code: "internal_error", extras: { error_id: "0123456789ab" } }],
    [503, { detail: "console_auth_not_configured" }, { code: "console_auth_not_configured" }],
  ])("%i %j", async (status, body, expected) => {
    const e = await fail(api(() => json(body, status)).listConversations());
    expect(e).toMatchObject({ status, ...expected });
    expect(e.message.length).toBeGreaterThan(0);
  });

  it("reads Retry-After on 429 and 503", async () => {
    const e429 = await fail(api(() => json({ detail: "too_many_auth_failures" }, 429, { "Retry-After": "42" })).listConversations());
    expect(e429).toMatchObject({ status: 429, code: "too_many_auth_failures", retryAfter: 42 });
    const e503 = await fail(api(() => json({ detail: "conversation_busy" }, 503, { "Retry-After": "5" })).takeover("x"));
    expect(e503).toMatchObject({ code: "conversation_busy", retryAfter: 5 });
  });

  it("a non-JSON error body keeps the status with code null", async () => {
    const e = await errorFromResponse(new Response("<html>Bad gateway</html>", { status: 502 }));
    expect(e).toMatchObject({ status: 502, code: null, extras: {} });
    expect(e.message).toBe("The console API answered 502.");
  });

  it("a network failure is status null, code network_error", async () => {
    const e = await fail(new HttpConsoleApi({ fetch: () => Promise.reject(new TypeError("Failed to fetch")) }).listConversations());
    expect(e).toMatchObject({ status: null, code: "network_error" });
  });

  it("a 200 that is not JSON is bad_response, never treated as data", async () => {
    const e = await fail(api(() => new Response("<html>login</html>", { status: 200 })).listConversations());
    expect(e).toMatchObject({ status: 200, code: "bad_response" });
  });
});
