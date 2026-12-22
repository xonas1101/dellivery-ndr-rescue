import { describe, expect, it } from "vitest";
import { ApiError } from "./api/client";
import type { DemoApi } from "./api/demo";
import { demoErrorMessage } from "./api/demo";
import * as F from "./api/demoFixtures";
import {
  chaosLabel,
  cooldownFrom,
  mergeMessages,
  phoneMessages,
  remindDisabled,
  remindFailure,
  remindInitial,
  runRemind,
  secondsLeft,
  sendCustomerTurn,
  settlePending,
  withoutWait,
  type RemindState,
} from "./demoChat";
import type { Message } from "./types";

const msg = (id: number, role: Message["role"], text = `m${id}`): Message => ({
  id,
  role,
  text,
  language: "hi",
  created_at: "2026-12-23T05:00:00Z",
  author: null,
  delivered: role !== "system",
});

const err = (status: number, code: string, retry: number | null = null) => new ApiError(demoErrorMessage(status, code, retry), status, code, {}, retry);

/** A DemoApi whose every method records the call; the given ones answer. */
function fakeDemo(over: Partial<DemoApi> = {}) {
  const calls: { name: string; args: unknown[] }[] = [];
  const record =
    (name: string, impl?: (...a: never[]) => Promise<unknown>) =>
    (...args: unknown[]) => {
      calls.push({ name, args });
      return impl ? (impl as (...a: unknown[]) => Promise<unknown>)(...args) : Promise.reject(new Error(`unexpected ${name}`));
    };
  const api = {
    mode: "http",
    getConfig: record("getConfig", over.getConfig),
    createNdr: record("createNdr", over.createNdr),
    playTurn: record("playTurn", over.playTurn),
    getSlotOptions: record("getSlotOptions", over.getSlotOptions),
    getChaos: record("getChaos", over.getChaos),
    setChaos: record("setChaos", over.setChaos),
    remind: record("remind", over.remind),
  } as unknown as DemoApi;
  return { api, calls };
}

describe("chat messages", () => {
  it("merges by id, oldest first, never twice; the newer copy wins", () => {
    const a = [msg(3, "agent"), msg(1, "agent")];
    const b = [msg(2, "customer"), { ...msg(3, "agent"), text: "server copy" }];
    const out = mergeMessages(a, b);
    expect(out.map((m) => m.id)).toEqual([1, 2, 3]);
    expect(out[2]!.text).toBe("server copy");
  });

  it("the phone never shows system notes", () => {
    expect(phoneMessages([msg(1, "agent"), msg(2, "system"), msg(3, "customer"), msg(4, "ops")]).map((m) => m.id)).toEqual([1, 3, 4]);
  });

  it("masked text is kept exactly as the server sent it", () => {
    const m = msg(9, "customer", "मेरा नाम [NAME_1] है, [PHONE_1]");
    expect(mergeMessages([], [m])[0]!.text).toBe("मेरा नाम [NAME_1] है, [PHONE_1]");
  });

  it("a pending bubble goes once a newer stored customer row arrives; a failed one stays", () => {
    const pending = [
      { localId: 1, text: "haan", afterId: 10, status: "sending" as const },
      { localId: 2, text: "x", afterId: 10, status: "failed" as const },
    ];
    expect(settlePending(pending, [msg(10, "customer"), msg(11, "agent")])).toHaveLength(2);
    expect(settlePending(pending, [msg(12, "customer", "[NAME_1]")]).map((p) => p.localId)).toEqual([2]);
  });
});

describe("cooldowns from Retry-After", () => {
  it("429 and 503 with Retry-After give a countdown", () => {
    const c = cooldownFrom(err(429, "demo_rate_limited", 14), 1_000);
    expect(c).toEqual({ until: 15_000, code: "demo_rate_limited" });
    expect(secondsLeft(c, 1_000)).toBe(14);
    expect(secondsLeft(c, 14_100)).toBe(1);
    expect(secondsLeft(c, 15_000)).toBe(0);
    expect(cooldownFrom(err(503, "tms_unavailable", 5), 0)?.until).toBe(5_000);
  });
  it("no header, other statuses or non-API errors give none", () => {
    expect(cooldownFrom(err(429, "demo_rate_limited"), 0)).toBeNull();
    expect(cooldownFrom(err(409, "reminder_not_sent", 5), 0)).toBeNull();
    expect(cooldownFrom(new Error("x"), 0)).toBeNull();
    expect(secondsLeft(null, 0)).toBe(0);
  });
});

describe("sendCustomerTurn", () => {
  it("sends {text} once and returns the agent replies", async () => {
    const { api, calls } = fakeDemo({ playTurn: async () => F.C8_3_TURN });
    const r = await sendCustomerTurn(api, "c1", "गुरु, 24 दिसंबर, सुबह");
    expect(r).toEqual({ kind: "ok", messages: F.C8_3_TURN.messages });
    expect(calls).toEqual([{ name: "playTurn", args: ["c1", { text: "गुरु, 24 दिसंबर, सुबह" }] }]);
  });
  it("blank text makes no request", async () => {
    const { api, calls } = fakeDemo();
    expect(await sendCustomerTurn(api, "c1", "  ")).toEqual({ kind: "empty" });
    expect(calls).toHaveLength(0);
  });
  it("a 429 comes back as an error carrying Retry-After", async () => {
    const { api } = fakeDemo({ playTurn: async () => Promise.reject(err(429, "demo_rate_limited", 9)) });
    const r = await sendCustomerTurn(api, "c1", "haan");
    expect(r.kind).toBe("error");
    if (r.kind === "error") expect(r.error.retryAfter).toBe(9);
  });
});

describe("non-responder follow-up button", () => {
  const now = () => 1_000;

  it("starts enabled with no reminder, disabled when the server already recorded one", () => {
    expect(remindInitial(null)).toEqual({ kind: "idle" });
    expect(remindDisabled(remindInitial(null), 0)).toBe(false);
    const s = remindInitial("2026-12-23T05:10:00Z");
    expect(s).toEqual({ kind: "sent", at: "2026-12-23T05:10:00Z" });
    expect(remindDisabled(s, 0)).toBe(true);
  });

  it("calls the endpoint exactly once with the id and returns the server's message only", async () => {
    const { api, calls } = fakeDemo({ remind: async () => F.C8_6_REMIND });
    const run = await runRemind(api, "c1", now);
    expect(calls).toEqual([{ name: "remind", args: ["c1"] }]);
    expect(run.messages).toEqual(F.C8_6_REMIND.messages);
    expect(run.state).toEqual({ kind: "sent", at: F.C8_6_REMIND.reminder_sent_at });
    expect(remindDisabled(run.state, 0)).toBe(true);
  });

  it("409 reminder_already_sent shows the notice and disables the button; no other request", async () => {
    const { api, calls } = fakeDemo({ remind: async () => Promise.reject(err(409, "reminder_already_sent")) });
    const run = await runRemind(api, "c1", now);
    expect(run.state).toEqual({ kind: "already_sent" });
    expect(run.messages).toEqual([]);
    expect(remindDisabled(run.state, 0)).toBe(true);
    expect(calls).toHaveLength(1);
  });

  it("409 reminder_not_sent explains why and leaves the button usable", async () => {
    const { api } = fakeDemo({ remind: async () => Promise.reject(err(409, "reminder_not_sent")) });
    const run = await runRemind(api, "c1", now);
    expect(run.state.kind).toBe("not_sent");
    if (run.state.kind === "not_sent") expect(run.state.message).toMatch(/customer spoke last/);
    expect(remindDisabled(run.state, 0)).toBe(false);
  });

  it("501 not_available says plainly the orchestrator part is missing and disables", async () => {
    const { api } = fakeDemo({ remind: async () => Promise.reject(err(501, "not_available")) });
    const run = await runRemind(api, "c1", now);
    expect(run.state.kind).toBe("not_available");
    if (run.state.kind === "not_available") expect(run.state.message).toMatch(/not available on this server yet/);
    expect(remindDisabled(run.state, 0)).toBe(true);
  });

  it("503 conversation_busy waits out Retry-After, then allows a retry", () => {
    const s = remindFailure(err(503, "conversation_busy", 5), 1_000);
    expect(s.kind).toBe("retry");
    expect(remindDisabled(s, 2_000)).toBe(true);
    expect(remindDisabled(s, 6_000)).toBe(false);
  });

  it("other errors (404, 403, 500, network) are shown and the button stays usable", () => {
    for (const e of [err(404, "conversation_not_found"), err(403, "csrf_rejected"), err(500, "internal_error"), new Error("boom")]) {
      const s = remindFailure(e, 0);
      expect(s.kind).toBe("error");
      expect(remindDisabled(s, 0)).toBe(false);
    }
  });

  it("is disabled while sending", () => {
    const s: RemindState = { kind: "sending" };
    expect(remindDisabled(s, 0)).toBe(true);
  });
});

describe("chaos label", () => {
  it("names the offered levels and shows any other server value as a percentage", () => {
    expect(chaosLabel(0)).toBe("Off");
    expect(chaosLabel(1)).toBe("Every write");
    expect(chaosLabel(0.25)).toBe("25%");
  });
});

describe("withoutWait", () => {
  it("drops the fixed wait tail so a live countdown can replace it", () => {
    expect(withoutWait(demoErrorMessage(429, "demo_rate_limited", 47))).toBe("The server is pacing the demo to protect the sandbox key.");
    expect(withoutWait(demoErrorMessage(503, "conversation_busy", null))).toBe("The conversation is busy with another turn.");
    expect(withoutWait(null)).toBeNull();
  });
});
