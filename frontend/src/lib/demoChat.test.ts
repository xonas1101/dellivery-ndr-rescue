import { describe, expect, it } from "vitest";
import { ApiError } from "./api/client";
import type { DemoApi } from "./api/demo";
import { demoErrorMessage } from "./api/demo";
import * as F from "./api/demoFixtures";
import {
  INITIAL_FLOW,
  chaosLabel,
  chatFlow,
  cooldownFrom,
  createNote,
  isUncertain,
  mergeRefresh,
  mergeMessages,
  paceNote,
  phoneMessages,
  phoneNote,
  phoneScroll,
  remindDisabled,
  remindFailure,
  remindInitial,
  remindNote,
  runRemind,
  runTurn,
  secondsLeft,
  sendCustomerTurn,
  settlePending,
  withoutWait,
  type ChatFlow,
  type ChatFlowEvent,
  type RemindState,
} from "./demoChat";
import { C6_4_DETAIL, C6_6_TIMELINE } from "./api/fixtures";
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

const A: ChatFlow = { ...INITIAL_FLOW, conversationId: "A" };
const start = (s: ChatFlow, conversationId: string, localId: number, text = "haan") => chatFlow(s, { type: "start", conversationId, localId, text, afterId: 10 });

describe("which errors leave the customer row unknown", () => {
  it("no answer, an unreadable answer and 5xx are uncertain; a busy conversation and 4xx are not", () => {
    for (const e of [new ApiError("x", null, "network_error"), err(500, "internal_error"), err(502, ""), new ApiError("x", 200, "bad_response")]) expect(isUncertain(e)).toBe(true);
    for (const e of [err(503, "conversation_busy", 5), err(429, "demo_rate_limited", 9), err(422, "invalid_request")]) expect(isUncertain(e)).toBe(false);
  });
});

describe("chatFlow: one conversation's sends", () => {
  it("a second turn does not start while one is in flight", () => {
    const s = start(A, "A", 1);
    expect(s.busyId).toBe(1);
    expect(start(s, "A", 2)).toBe(s);
  });
  it("results for a conversation that is no longer open change nothing, and nothing stays busy", () => {
    const b = chatFlow(start(A, "A", 1), { type: "open", conversationId: "B" });
    expect(b).toEqual({ ...INITIAL_FLOW, conversationId: "B" });
    expect(chatFlow(b, { type: "ok", conversationId: "A", localId: 1 })).toBe(b);
    expect(chatFlow(b, { type: "fail", conversationId: "A", localId: 1, error: err(429, "demo_rate_limited", 9), now: 0 })).toBe(b);
    expect(chatFlow(b, { type: "remind", conversationId: "A", state: { kind: "already_sent" } })).toBe(b);
    expect(start(b, "B", 2).busyId).toBe(2);
  });
  it("back on A, the old turn's result does not end a newer one", () => {
    let s = chatFlow(start(A, "A", 1), { type: "open", conversationId: "B" });
    s = start(chatFlow(s, { type: "open", conversationId: "A" }), "A", 2);
    expect(chatFlow(s, { type: "ok", conversationId: "A", localId: 1 })).toBe(s);
    expect(chatFlow(s, { type: "ok", conversationId: "A", localId: 2 }).busyId).toBeNull();
  });
  it("a refused turn is Not sent; an uncertain one is Not confirmed and says to check first", () => {
    const refused = chatFlow(start(A, "A", 1), { type: "fail", conversationId: "A", localId: 1, error: err(503, "conversation_busy", 5), now: 0 });
    expect(refused).toMatchObject({ busyId: null, cooldown: { until: 5000 }, pending: [{ status: "failed" }] });
    const unsure = chatFlow(start(A, "A", 1), { type: "fail", conversationId: "A", localId: 1, error: err(500, "internal_error"), now: 0 });
    expect(unsure).toMatchObject({ busyId: null, pending: [{ status: "unconfirmed" }] });
    expect(unsure.error).toMatch(/may or may not have been stored/);
  });
  it("the unconfirmed bubble and its note go once a newer stored customer row arrives", () => {
    const unsure = chatFlow(start(A, "A", 1), { type: "fail", conversationId: "A", localId: 1, error: err(500, "internal_error"), now: 0 });
    expect(chatFlow(unsure, { type: "messages", conversationId: "A", messages: [msg(10, "customer"), msg(11, "agent")] })).toBe(unsure);
    expect(chatFlow(unsure, { type: "messages", conversationId: "A", messages: [msg(12, "customer")] })).toMatchObject({ pending: [], error: null });
  });
  it("a row that arrived before the error leaves no claim that it may be missing", () => {
    let s = chatFlow(start(A, "A", 1), { type: "messages", conversationId: "A", messages: [msg(12, "customer")] });
    s = chatFlow(s, { type: "fail", conversationId: "A", localId: 1, error: err(500, "internal_error"), now: 0 });
    expect(s).toMatchObject({ busyId: null, pending: [], error: "The server hit an error." });
  });
});

describe("runTurn", () => {
  const run = (playTurn: DemoApi["playTurn"], refresh: () => Promise<unknown> = async () => undefined) => {
    const { api, calls } = fakeDemo({ playTurn });
    const seen: string[] = [];
    const result = runTurn({
      api,
      conversationId: "A",
      text: "haan",
      localId: 1,
      afterId: 10,
      now: () => 0,
      dispatch: (e: ChatFlowEvent) => void seen.push(e.type),
      onMessages: () => void seen.push("messages"),
      refresh: () => {
        seen.push("refresh");
        return refresh();
      },
    });
    return { result, calls, seen };
  };

  it("is accepted as soon as the server answered, without waiting for the refresh, so the draft clears with the busy flag", async () => {
    const r = run(async () => F.C8_3_TURN, () => new Promise(() => undefined));
    expect(await r.result).toBe(true);
    expect(r.seen).toEqual(["start", "messages", "ok", "refresh"]);
    expect(r.calls).toHaveLength(1);
  });
  it("an uncertain error refreshes and takes the text out of the composer, so Enter cannot send it twice", async () => {
    const r = run(async () => Promise.reject(err(500, "internal_error")), async () => Promise.reject(new Error("down")));
    expect(await r.result).toBe(true);
    expect(r.seen).toEqual(["start", "fail", "refresh"]);
  });
  it("a refused turn keeps the draft and reads nothing again", async () => {
    const r = run(async () => Promise.reject(err(429, "demo_rate_limited", 9)));
    expect(await r.result).toBe(false);
    expect(r.seen).toEqual(["start", "fail"]);
  });
});

describe("mergeRefresh: overlapping refreshes", () => {
  const b = (n: number, state: "COLLECTING" | "RESOLVED") => ({ detail: { ...C6_4_DETAIL, state }, messages: [msg(1, "agent")], timeline: C6_6_TIMELINE.items.slice(0, n) });
  it("an older answer that lands last removes no trace row and does not roll the detail back", () => {
    const r = mergeRefresh(b(5, "RESOLVED"), b(3, "COLLECTING"), true);
    expect(r.timeline).toHaveLength(5);
    expect(r.detail.state).toBe("RESOLVED");
  });
  it("a newer answer takes the detail; another conversation replaces everything", () => {
    expect(mergeRefresh(b(3, "COLLECTING"), b(5, "RESOLVED"), false)).toMatchObject({ detail: { state: "RESOLVED" } });
    const other = { ...b(2, "COLLECTING"), detail: { ...C6_4_DETAIL, id: "other" } };
    expect(mergeRefresh(b(5, "RESOLVED"), other, false)).toBe(other);
    expect(mergeRefresh(null, other, false)).toBe(other);
  });
});

describe("notes while the server makes us wait", () => {
  const c = { until: 10_000, code: "demo_rate_limited" };
  const m = demoErrorMessage(429, "demo_rate_limited", 10);
  const open = { state: "COLLECTING", agent_paused: false, taken_over_by: null } as const;

  it("phone: the announced text stays the same while only the tick counts down", () => {
    const at1 = phoneNote(open, m, c, 1_000)!;
    const at2 = phoneNote(open, m, c, 2_000)!;
    expect(at1.text).toBe(at2.text);
    expect(at1.text).not.toMatch(/\d/);
    expect([at1.tick, at2.tick]).toEqual(["Sending opens in 9 s.", "Sending opens in 8 s."]);
  });
  it("phone: when the wait ends it says you can send again, not the old seconds", () => {
    expect(phoneNote(open, m, c, 10_000)).toEqual({ text: "The wait is over. You can send again.", tick: null });
    expect(phoneNote({ ...open, state: "CLOSED" }, m, c, 10_000)?.text).toBe("This conversation is closed.");
    expect(phoneNote(open, "boom", null, 0)).toEqual({ text: "boom", tick: null });
    expect(phoneNote(open, null, null, 0)).toBeNull();
    expect(phoneNote({ ...open, agent_paused: true, taken_over_by: "ops" }, null, null, 0)?.text).toMatch(/^ops holds/);
  });
  it("create: no frozen seconds during the wait, and a clear end", () => {
    expect(createNote(m, c, 1_000)).toEqual({ text: "The server is pacing the demo to protect the sandbox key.", over: false });
    expect(createNote(m, c, 10_000)).toEqual({ text: "The wait is over. You can create a new NDR.", over: true });
    expect(createNote("boom", null, 0)).toEqual({ text: "boom", over: false });
    expect(createNote(null, c, 0)).toBeNull();
  });
  it("follow-up and pacing: same split between announced text and tick", () => {
    const busy = demoErrorMessage(503, "conversation_busy", 5);
    expect(remindNote(busy, c, 1_000)).toEqual({ text: "The conversation is busy with another turn.", tick: "Try again in 9 s." });
    expect(remindNote(busy, c, 10_000)).toEqual({ text: "The wait is over. You can send the follow-up again.", tick: null });
    const p1 = paceNote(c, c, 20, 1_000);
    expect(p1.text).toBe(paceNote(c, c, 20, 2_000).text);
    expect(p1.tick).toBe("New NDR in 9 s. Customer turn in 9 s.");
    expect(paceNote(null, null, 20, 0)).toEqual({ text: "No wait requested by the server.", tick: null });
  });
});

describe("phoneScroll", () => {
  it("the first load jumps, a new message may scroll smoothly, a hidden tab and layout changes jump", () => {
    expect(phoneScroll(0, 6, false)).toBe("instant");
    expect(phoneScroll(6, 7, false)).toBe("auto");
    expect(phoneScroll(6, 7, true)).toBe("instant");
    expect(phoneScroll(7, 7, false)).toBe("instant");
  });
});
