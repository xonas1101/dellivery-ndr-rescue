import { describe, expect, it } from "vitest";
import { ApiError } from "./client";
import { DEMO_TEXT_MAX, HttpDemoApi, buildSendPayload, demoErrorMessage } from "./demo";
import * as F from "./demoFixtures";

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
const ID = F.C8_2_CREATE.conversation_id;

function expectPost(c: Call, url: string, body: unknown) {
  expect(c.url).toBe(url);
  expect(c.init.method).toBe("POST");
  expect(headersOf(c)["Content-Type"]).toBe("application/json");
  expect(headersOf(c)["X-Console"]).toBe("1");
  expect(headersOf(c).Authorization).toBeUndefined();
  expect(c.init.credentials).toBe("same-origin");
  expect(JSON.parse(c.init.body as string)).toEqual(body);
}

describe("HttpDemoApi requests (C8)", () => {
  it("GET config, slot options and chaos are relative, same-origin, with no CSRF headers or body", async () => {
    const { fn, calls } = fakeFetch((url) =>
      json(url.endsWith("/config") ? F.C8_1_CONFIG : url.endsWith("/chaos") ? F.C8_5_CHAOS : F.C8_4_SLOTS),
    );
    const api = new HttpDemoApi({ fetch: fn });
    expect(await api.getConfig()).toEqual(F.C8_1_CONFIG);
    expect(await api.getSlotOptions(ID)).toEqual(F.C8_4_SLOTS);
    expect(await api.getChaos()).toEqual(F.C8_5_CHAOS);
    expect(calls.map((c) => c.url)).toEqual(["/api/demo/config", `/api/demo/conversations/${ID}/slot-options`, "/api/demo/chaos"]);
    for (const c of calls) {
      expect(c.init.method).toBe("GET");
      expect(c.init.body).toBeUndefined();
      expect(c.init.credentials).toBe("same-origin");
      expect(headersOf(c)["X-Console"]).toBeUndefined();
    }
  });

  it("create POSTs reason, language and a trimmed name; omits an empty name", async () => {
    const { fn, calls } = fakeFetch(() => json(F.C8_2_CREATE, 201));
    const api = new HttpDemoApi({ fetch: fn });
    expect(await api.createNdr({ reason_code: "CUSTOMER_NOT_REACHABLE", language: "hi", customer_name: "  Asha Rao " })).toEqual(F.C8_2_CREATE);
    await api.createNdr({ reason_code: "ADDRESS_ISSUE", language: "ta", customer_name: "   " });
    expectPost(calls[0]!, "/api/demo/ndrs", { reason_code: "CUSTOMER_NOT_REACHABLE", language: "hi", customer_name: "Asha Rao" });
    expectPost(calls[1]!, "/api/demo/ndrs", { reason_code: "ADDRESS_ISSUE", language: "ta" });
  });

  it("the customer name is never in the URL", async () => {
    const { fn, calls } = fakeFetch(() => json(F.C8_2_CREATE, 201));
    await new HttpDemoApi({ fetch: fn }).createNdr({ reason_code: "COD_NOT_READY", language: "en", customer_name: "Ravi" });
    expect(calls[0]!.url).not.toMatch(/Ravi/);
  });

  it("play POSTs {text} and returns the C8.3 body", async () => {
    const { fn, calls } = fakeFetch(() => json(F.C8_3_TURN));
    const res = await new HttpDemoApi({ fetch: fn }).playTurn(ID, { text: "गुरु, 24 दिसंबर, सुबह" });
    expect(res).toEqual(F.C8_3_TURN);
    expectPost(calls[0]!, `/api/demo/conversations/${ID}/messages`, { text: "गुरु, 24 दिसंबर, सुबह" });
  });

  it("chaos POSTs {lost_response_rate}", async () => {
    const { fn, calls } = fakeFetch(() => json(F.C8_5_CHAOS));
    expect(await new HttpDemoApi({ fetch: fn }).setChaos(0.5)).toEqual(F.C8_5_CHAOS);
    expectPost(calls[0]!, "/api/demo/chaos", { lost_response_rate: 0.5 });
  });

  it("remind POSTs exactly {} once and returns the C8.6 body", async () => {
    const { fn, calls } = fakeFetch(() => json(F.C8_6_REMIND));
    expect(await new HttpDemoApi({ fetch: fn }).remind(ID)).toEqual(F.C8_6_REMIND);
    expect(calls).toHaveLength(1);
    expectPost(calls[0]!, `/api/demo/conversations/${ID}/remind`, {});
    expect(calls[0]!.init.body).toBe("{}");
  });

  it("encodes the conversation id in the path", async () => {
    const { fn, calls } = fakeFetch(() => json(F.C8_4_SLOTS));
    await new HttpDemoApi({ fetch: fn }).getSlotOptions("a/b");
    expect(calls[0]!.url).toBe("/api/demo/conversations/a%2Fb/slot-options");
  });
});

describe("HttpDemoApi errors (every C8 table entry)", () => {
  const cases: [string, number, string, Record<string, string>?, number?][] = [
    ["flag off", 404, "Not Found"],
    ["unknown or non-demo id", 404, "conversation_not_found"],
    ["bad body", 422, "invalid_request"],
    ["pacing or budget", 429, "demo_rate_limited", { "Retry-After": "14" }, 14],
    ["sandbox down", 503, "tms_unavailable", { "Retry-After": "5" }, 5],
    ["no key", 503, "demo_not_configured"],
    ["busy", 503, "conversation_busy", { "Retry-After": "5" }, 5],
    ["csrf", 403, "csrf_rejected"],
    ["reminder twice", 409, "reminder_already_sent"],
    ["reminder declined", 409, "reminder_not_sent"],
    ["no remind_now yet", 501, "not_available"],
    ["auth", 401, "unauthorized"],
  ];
  for (const [name, status, code, headers, retry] of cases) {
    it(`${status} ${code} (${name}) maps to ApiError with the code${retry ? " and Retry-After" : ""}`, async () => {
      const { fn } = fakeFetch(() => json({ detail: code }, status, headers ?? {}));
      const err = await new HttpDemoApi({ fetch: fn }).remind(ID).catch((e: unknown) => e);
      expect(err).toBeInstanceOf(ApiError);
      const e = err as ApiError;
      expect(e.status).toBe(status);
      expect(e.code).toBe(code);
      expect(e.retryAfter).toBe(retry ?? null);
      expect(e.message).toBe(demoErrorMessage(status, code, retry ?? null));
      expect(e.message.length).toBeGreaterThan(10);
    });
  }

  it("429 message names the wait from Retry-After", async () => {
    const { fn } = fakeFetch(() => json({ detail: "demo_rate_limited" }, 429, { "Retry-After": "7" }));
    const e = (await new HttpDemoApi({ fetch: fn }).createNdr({ reason_code: "ADDRESS_ISSUE", language: "en" }).catch((x: unknown) => x)) as ApiError;
    expect(e.message).toContain("7 s");
  });

  it("500 internal_error keeps the error id", async () => {
    const { fn } = fakeFetch(() => json({ detail: "internal_error", error_id: "a1b2c3d4e5f6" }, 500));
    const e = (await new HttpDemoApi({ fetch: fn }).remind(ID).catch((x: unknown) => x)) as ApiError;
    expect(e.code).toBe("internal_error");
    expect(e.extras.error_id).toBe("a1b2c3d4e5f6");
    expect(e.message).toContain("a1b2c3d4e5f6");
  });

  it("a network failure is network_error with no status", async () => {
    const e = (await new HttpDemoApi({ fetch: async () => Promise.reject(new TypeError("x")) }).getConfig().catch((x: unknown) => x)) as ApiError;
    expect(e.status).toBeNull();
    expect(e.code).toBe("network_error");
  });

  it("a non-JSON error body keeps the status", async () => {
    const { fn } = fakeFetch(() => new Response("<html>bad gateway</html>", { status: 502 }));
    const e = (await new HttpDemoApi({ fetch: fn }).getConfig().catch((x: unknown) => x)) as ApiError;
    expect(e.status).toBe(502);
    expect(e.code).toBeNull();
  });
});

describe("buildSendPayload (the one send path)", () => {
  it("returns null for blank text", () => {
    expect(buildSendPayload("")).toBeNull();
    expect(buildSendPayload("   \n ")).toBeNull();
  });
  it("keeps the text as typed (the server stores and masks it)", () => {
    expect(buildSendPayload(" haan ")).toEqual({ text: " haan " });
  });
  it("cuts to 4,000 characters like the server", () => {
    const p = buildSendPayload("x".repeat(DEMO_TEXT_MAX + 50));
    expect(p!.text).toHaveLength(DEMO_TEXT_MAX);
  });
});
