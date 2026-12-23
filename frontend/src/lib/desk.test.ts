import { describe, expect, it } from "vitest";
import { ApiError, isUncertain } from "./api/client";
import * as F from "./api/fixtures";
import { HttpConsoleApi } from "./api/http";
import {
  INITIAL_DESK,
  MAX_OPS_TEXT,
  addSentMessage,
  applyControl,
  applyRead,
  confirmCopy,
  createReadOrder,
  deskReducer,
  deskView,
  describeDeskError,
  draftProblem,
  reasonLabel,
  reconcileBundle,
  undeliveredNote,
  warningText,
  type DeskAction,
  type DeskState,
} from "./desk";
import type { Bundle } from "./liveApply";
import type { ConversationDetail } from "./types";

const D = F.C6_4_DETAIL;
const detail = (over: Partial<ConversationDetail> = {}): ConversationDetail => ({ ...D, ...over });

/** An HttpConsoleApi whose fetch answers with one C6.2 error fixture, so errors are parsed as in production. */
async function errorOf(fx: { status: number; body: object; headers?: Record<string, string> }, call: DeskAction = "send"): Promise<unknown> {
  const api = new HttpConsoleApi({
    fetch: async () => new Response(JSON.stringify(fx.body), { status: fx.status, headers: { "Content-Type": "application/json", ...(fx.headers ?? {}) } }),
  });
  try {
    if (call === "takeover") await api.takeover(D.id);
    else if (call === "hand_back") await api.handBack(D.id);
    else await api.sendOpsMessage(D.id, "hello");
  } catch (e) {
    return e;
  }
  throw new Error("expected the call to fail");
}

describe("deskView: who may do what", () => {
  it("eval conversations are read-only: no buttons and no composer", () => {
    for (const over of [{}, { agent_paused: true, taken_over_by: "ops" }, { state: "CLOSED" as const }]) {
      const v = deskView(detail({ channel: "eval", ...over }), "ops");
      expect(v).toMatchObject({ readOnly: true, canTakeOver: false, canHandBack: false, composer: "hidden" });
    }
  });
  it("an open web conversation offers takeover only; the composer stays hidden", () => {
    const v = deskView(detail(), null);
    expect(v).toMatchObject({ readOnly: false, canTakeOver: true, canHandBack: false, composer: "hidden", holder: null });
    expect(v.note).toMatch(/Waiting for the desk/);
    expect(deskView(detail({ state: "COLLECTING" }), null).note).toMatch(/agent is replying/);
  });
  it("taken over (by me, or user unknown): hand-back and an enabled composer, holder shown", () => {
    for (const me of ["ops", null]) {
      const v = deskView(detail(F.C6_7_CONTROL), me);
      expect(v).toMatchObject({ holder: "ops", canTakeOver: false, canHandBack: true, composer: "enabled", heldByOther: false });
    }
  });
  it("held by someone else (known user): nothing enabled and the holder is named", () => {
    const v = deskView(detail({ agent_paused: true, taken_over_by: "Fatima K." }), "ops");
    expect(v).toMatchObject({ heldByOther: true, canHandBack: false, canTakeOver: false, composer: "hidden", holder: "Fatima K." });
    expect(v.note).toContain("Fatima K.");
  });
  it("a holder the server named as someone else is treated as held by other, even with the user unknown", () => {
    const d = detail({ agent_paused: true, taken_over_by: "Fatima K." });
    expect(deskView(d, null).note).toMatch(/only Fatima K\. can reply/);
    expect(deskView(d, null, ["Fatima K."])).toMatchObject({ heldByOther: true, canHandBack: false, composer: "hidden" });
  });
  it("a paused row with a null holder counts as nobody's but still paused (C6.10)", () => {
    const v = deskView(detail({ agent_paused: true, taken_over_by: null }), "ops");
    expect(v).toMatchObject({ holder: null, paused: true, heldByOther: false, canHandBack: true, composer: "enabled" });
  });
  it("closed: no takeover; if still held, hand-back stays possible but the composer is disabled", () => {
    expect(deskView(detail({ state: "CLOSED" }), null)).toMatchObject({ canTakeOver: false, canHandBack: false, composer: "hidden" });
    expect(deskView(detail({ state: "CLOSED", agent_paused: true, taken_over_by: "ops" }), "ops")).toMatchObject({ canHandBack: true, composer: "disabled" });
  });
  it("opted out and not held: takeover is offered with a warning that nothing can be sent", () => {
    expect(deskView(detail({ opted_out: true }), null)).toMatchObject({ canTakeOver: true, optedOut: true });
    expect(deskView(detail({ opted_out: true }), null).note).toMatch(/no message can be sent/);
  });
  it("opted out while held: composer stays usable (the server decides) and the note warns", () => {
    const v = deskView(detail({ agent_paused: true, taken_over_by: "ops", opted_out: true }), "ops");
    expect(v).toMatchObject({ composer: "enabled", optedOut: true });
    expect(v.note).toMatch(/opted out/);
  });
});

describe("describeDeskError: every C6.5/C6.7 error path, parsed from the C6.2 fixtures", () => {
  it("503 conversation_busy carries Retry-After and is retryable; nothing changed", async () => {
    for (const a of ["takeover", "hand_back", "send"] as const) {
      const info = describeDeskError(a, await errorOf(F.C6_2_ERRORS.busy, a));
      expect(info).toMatchObject({ code: "conversation_busy", retryAfterS: 5, retryable: true });
      expect(info.body).toMatch(/Try again in 5 s/);
    }
  });
  it("409 taken_over_by_other names the holder and asks for a reload", async () => {
    const info = describeDeskError("takeover", await errorOf(F.C6_2_ERRORS.taken_over_by_other, "takeover"));
    expect(info).toMatchObject({ holder: "Fatima K.", reload: true, retryable: false });
    expect(info.body).toContain("Fatima K.");
  });
  it("500 on hand-back says it was rolled back, keeps the error id and allows a retry", async () => {
    const info = describeDeskError("hand_back", await errorOf(F.C6_2_ERRORS.internal_error, "hand_back"));
    expect(info).toMatchObject({ code: "internal_error", errorId: "9f3c2a1b7e4d", retryable: true });
    expect(info.body).toMatch(/still hold the conversation/);
  });
  it("409 opted_out on send says nothing was sent and keeps the draft", async () => {
    const info = describeDeskError("send", await errorOf(F.C6_2_ERRORS.opted_out));
    expect(info).toMatchObject({ code: "opted_out", nothingSent: true, keepDraft: true });
    expect(info.title).toMatch(/opted out/);
    expect(info.body).toMatch(/Nothing was sent/);
  });
  it("422 promise_blocked lists the reasons and keeps the draft", async () => {
    const info = describeDeskError("send", await errorOf(F.C6_2_ERRORS.promise_blocked));
    expect(info).toMatchObject({ code: "promise_blocked", reasons: ["discount"], keepDraft: true, nothingSent: true });
  });
  it("409 not_taken_over, conversation_closed and eval read-only reload the conversation", async () => {
    for (const fx of [F.C6_2_ERRORS.not_taken_over, F.C6_2_ERRORS.closed, F.C6_2_ERRORS.eval_read_only]) {
      const info = describeDeskError("send", await errorOf(fx));
      expect(info).toMatchObject({ reload: true, nothingSent: true, keepDraft: true });
    }
    expect(describeDeskError("hand_back", await errorOf(F.C6_2_ERRORS.not_taken_over, "hand_back")).body).toMatch(/nothing to hand back/);
    expect(describeDeskError("takeover", await errorOf(F.C6_2_ERRORS.closed, "takeover")).body).toMatch(/cannot be taken over/);
  });
  it("422 invalid_request and 403 csrf_rejected are not retryable", async () => {
    expect(describeDeskError("send", await errorOf(F.C6_2_ERRORS.invalid_request))).toMatchObject({ retryable: false, keepDraft: true });
    const csrf = describeDeskError("takeover", await errorOf(F.C6_2_ERRORS.csrf, "takeover"));
    expect(csrf).toMatchObject({ code: "csrf_rejected", retryable: false, nothingSent: false });
  });
  it("a network failure on send does not claim nothing was sent, and reloads", () => {
    const info = describeDeskError("send", new ApiError("x", null, "network_error"));
    expect(info).toMatchObject({ nothingSent: false, reload: true, retryable: true, keepDraft: true });
    expect(info.body).toMatch(/may or may not/);
  });
  it.each<[string, () => Promise<Response>]>([
    ["no answer", async () => Promise.reject(new TypeError("fetch failed"))],
    ["502 without a code", async () => new Response("<html>Bad gateway</html>", { status: 502 })],
    ["201 with an unreadable body", async () => new Response("<html>", { status: 201 })],
    ["500 internal_error", async () => new Response(JSON.stringify(F.C6_2_ERRORS.internal_error.body), { status: 500 })],
  ])("send, %s: Not confirmed, never Not sent, and a reload", async (_name, fetch) => {
    const e = await new HttpConsoleApi({ fetch }).sendOpsMessage(D.id, "hello").catch((x: unknown) => x);
    const info = describeDeskError("send", e);
    expect(info).toMatchObject({ title: "Not confirmed.", nothingSent: false, reload: true, keepDraft: true });
    expect(info.body).toMatch(/may or may not have been stored/);
    expect(info.body).toMatch(/check it before sending again/);
    expect(info.body).not.toMatch(/nothing (?:was sent|changed)|not sent/i);
  });
  it("send, every clear refusal: the title says Not sent", async () => {
    const { internal_error: _i, ...refusals } = F.C6_2_ERRORS;
    for (const [name, fx] of Object.entries(refusals)) {
      const e = await errorOf(fx);
      expect(isUncertain(e as ApiError), name).toBe(false);
      const info = describeDeskError("send", e);
      expect(info.title, name).toMatch(/^Not sent[.:]/);
      expect(info.nothingSent, name).toBe(true);
    }
    expect(describeDeskError("send", new ApiError("x", 503, "console_auth_not_configured")).title).toBe("Not sent.");
  });
  it("takeover and hand-back without a usable answer: not confirmed, and a reload", () => {
    for (const e of [new ApiError("x", null, "network_error"), new ApiError("x", 502, null), new ApiError("x", 200, "bad_response")]) {
      const info = describeDeskError("takeover", e);
      expect(info).toMatchObject({ title: "Take over not confirmed.", reload: true, retryable: true });
      expect(info.body).toMatch(/check who holds it/);
    }
  });
  it("an unknown 5xx is retryable; a non-ApiError still yields text", () => {
    expect(describeDeskError("takeover", new ApiError("x", 502, null))).toMatchObject({ retryable: true });
    expect(describeDeskError("takeover", new Error("boom")).body).toBeTruthy();
  });
  it("labels guard reasons; unknown codes pass through readable", () => {
    expect(reasonLabel("free_delivery")).toBe("free delivery");
    expect(reasonLabel("some_new_rule")).toBe("some new rule");
  });
});

describe("deskReducer: state transitions", () => {
  const OPEN: DeskState = { ...INITIAL_DESK, conversationId: "A" };
  const ctl = F.C6_7_CONTROL;
  const busy = describeDeskError("takeover", new ApiError("x", 503, "conversation_busy", {}, 5));

  it("ask → cancel closes the dialog without a request", () => {
    let s = deskReducer(OPEN, { type: "ask", action: "takeover" });
    expect(s.confirming).toBe("takeover");
    s = deskReducer(s, { type: "cancel" });
    expect(s).toEqual(OPEN);
  });
  it("ask → start → control_ok: pending while in flight, never done before the server answers; learns the user", () => {
    let s = deskReducer(OPEN, { type: "ask", action: "takeover" });
    s = deskReducer(s, { type: "start", conversationId: "A", action: "takeover" });
    expect(s).toMatchObject({ confirming: null, pending: "takeover" });
    s = deskReducer(s, { type: "control_ok", conversationId: "A", action: "takeover", response: ctl });
    expect(s).toMatchObject({ pending: null, error: null, deskUser: "ops" });
  });
  it("hand-back success keeps the known user (the response has taken_over_by null)", () => {
    const s0: DeskState = { ...OPEN, deskUser: "ops", pending: "hand_back" };
    const s = deskReducer(s0, { type: "control_ok", conversationId: "A", action: "hand_back", response: { ...ctl, agent_paused: false, taken_over_by: null } });
    expect(s.deskUser).toBe("ops");
  });
  it("a second start while one is in flight is ignored (no double submit)", () => {
    const s = deskReducer({ ...OPEN, pending: "send" }, { type: "start", conversationId: "A", action: "send" });
    expect(s.pending).toBe("send");
    expect(deskReducer({ ...OPEN, pending: "send" }, { type: "ask", action: "hand_back" }).confirming).toBeNull();
  });
  it("fail records the error and when a retry is allowed (Retry-After)", () => {
    const s = deskReducer({ ...OPEN, pending: "takeover" }, { type: "fail", conversationId: "A", action: "takeover", info: busy, now: 1000 });
    expect(s.pending).toBeNull();
    expect(s.error).toMatchObject({ action: "takeover", retryAt: 6000 });
    expect(deskReducer(s, { type: "dismiss" }).error).toBeNull();
  });
  it("send_ok records delivery and warnings and learns the author; the next send clears them", () => {
    let s = deskReducer({ ...OPEN, pending: "send" }, { type: "send_ok", conversationId: "A", message: F.C6_5_SEND.message, delivered: false, warnings: ["booking_claim_without_confirmed_op"] });
    expect(s.sent).toEqual({ messageId: 120, delivered: false, warnings: ["booking_claim_without_confirmed_op"] });
    expect(s.deskUser).toBe("ops");
    s = deskReducer(s, { type: "start", conversationId: "A", action: "send" });
    expect(s.sent).toBeNull();
  });
  it("a 409 taken_over_by_other remembers that holder is not this user", () => {
    const info = describeDeskError("hand_back", new ApiError("x", 409, "taken_over_by_other", { taken_over_by: "Fatima K." }));
    let s = deskReducer({ ...OPEN, pending: "hand_back" }, { type: "fail", conversationId: "A", action: "hand_back", info, now: 0 });
    s = deskReducer({ ...s, pending: "send" }, { type: "fail", conversationId: "A", action: "send", info, now: 0 });
    expect(s.notMe).toEqual(["Fatima K."]);
  });
  it("switching conversations resets the flow but keeps what is known about users", () => {
    const s = deskReducer({ ...OPEN, deskUser: "ops", notMe: ["Fatima K."], confirming: "hand_back", error: { action: "send", info: busy, retryAt: 1 } }, { type: "switch", conversationId: "A" });
    expect(s).toEqual({ ...OPEN, deskUser: "ops", notMe: ["Fatima K."] });
  });

  it("results for a conversation that is no longer open are ignored: no error, notice or retry on the next one", () => {
    const onA = deskReducer(OPEN, { type: "start", conversationId: "A", action: "takeover" });
    const onB = deskReducer(onA, { type: "switch", conversationId: "B" });
    expect(onB).toMatchObject({ conversationId: "B", pending: null, error: null });
    expect(deskReducer(onB, { type: "fail", conversationId: "A", action: "takeover", info: busy, now: 0 })).toBe(onB);
    expect(deskReducer(onB, { type: "control_ok", conversationId: "A", action: "takeover", response: ctl })).toBe(onB);
    expect(deskReducer(onB, { type: "send_ok", conversationId: "A", message: F.C6_5_SEND.message, delivered: true, warnings: [] })).toBe(onB);
  });
  it("a late result of A does not end B's own request, and B can always start one", () => {
    let s = deskReducer(deskReducer(OPEN, { type: "start", conversationId: "A", action: "send" }), { type: "switch", conversationId: "B" });
    s = deskReducer(s, { type: "start", conversationId: "B", action: "send" });
    expect(s.pending).toBe("send");
    expect(deskReducer(s, { type: "fail", conversationId: "A", action: "send", info: busy, now: 0 }).pending).toBe("send");
  });
});

describe("applying server answers", () => {
  const bundle = (): Bundle => ({ detail: D, messages: F.C6_5_MESSAGES.items.slice(0, 2), timeline: F.C6_6_TIMELINE.items.slice(0, 3) });

  it("applyControl copies the C6.7 response fields onto the detail, only for the same id", () => {
    const d = applyControl(D, F.C6_7_CONTROL);
    expect(d).toMatchObject({ agent_paused: true, taken_over_by: "ops", needs_human: false, state: "HANDOFF", shipment: D.shipment });
    expect(applyControl(D, { ...F.C6_7_CONTROL, id: "other" })).toBe(D);
  });
  it("addSentMessage inserts the 201 message once (the stream may have delivered it first)", () => {
    const b = addSentMessage(bundle(), F.C6_5_SEND.message);
    expect(b.messages.map((m) => m.id)).toEqual([118, 119, 120]);
    expect(addSentMessage(b, F.C6_5_SEND.message)).toBe(b);
  });
  it("reconcileBundle takes the server detail and keeps live rows the read missed", () => {
    const cur = addSentMessage(bundle(), F.C6_5_SEND.message);
    const fresh: Bundle = { detail: applyControl(D, F.C6_7_CONTROL), messages: F.C6_5_MESSAGES.items.slice(0, 2), timeline: F.C6_6_TIMELINE.items };
    const r = reconcileBundle(cur, fresh);
    expect(r.detail.agent_paused).toBe(true);
    expect(r.messages.map((m) => m.id)).toEqual([118, 119, 120]);
    expect(r.timeline).toHaveLength(F.C6_6_TIMELINE.items.length);
  });
});

describe("console reads that overlap (R-07 L4)", () => {
  const start = (): Bundle => ({ detail: { ...D, agent_paused: false, taken_over_by: null }, messages: F.C6_5_MESSAGES.items.slice(0, 1), timeline: [] });
  const held = { ...F.C6_7_CONTROL, agent_paused: true, taken_over_by: "ops" };
  const free = { ...held, agent_paused: false, taken_over_by: null };

  it("quick takeover and hand-back: the takeover's read landing last does not show taken over", () => {
    const order = createReadOrder();
    let b: Bundle | null = start();
    b = { ...b, detail: applyControl(b.detail, held) };
    order.supersede();
    const first = order.begin();
    const firstRead = { detail: applyControl(D, held), messages: F.C6_5_MESSAGES.items.slice(0, 2), timeline: F.C6_6_TIMELINE.items };
    b = { ...b, detail: applyControl(b.detail, free) };
    order.supersede();
    const second = order.begin();
    b = applyRead(b, { detail: applyControl(D, free) }, order.land(second));
    b = applyRead(b, firstRead, order.land(first));
    expect(b!.detail).toMatchObject({ agent_paused: false, taken_over_by: null });
    // Its rows are still used.
    expect(b!.messages).toHaveLength(2);
    expect(b!.timeline).toHaveLength(F.C6_6_TIMELINE.items.length);
  });
  it("a read from before an action is outdated as soon as the action's answer is in, even if the next read fails", () => {
    const order = createReadOrder();
    const read = order.begin();
    order.supersede();
    expect(order.land(read)).toBe(true);
  });
  it("reads in order are used; a read of another conversation changes nothing", () => {
    const order = createReadOrder();
    const [a, c] = [order.begin(), order.begin()];
    expect([order.land(a), order.land(c), order.land(a)]).toEqual([false, false, true]);
    const b = start();
    expect(applyRead(b, { detail: applyControl(D, held) }, false)!.detail.taken_over_by).toBe("ops");
    expect(applyRead(b, { detail: { ...D, id: "other" } }, false)).toBe(b);
    expect(applyRead(null, { detail: D }, false)).toBeNull();
  });
});

describe("composer helpers", () => {
  it("draftProblem rejects empty, whitespace-only and over-long text", () => {
    expect(draftProblem("")).toBeTruthy();
    expect(draftProblem("   \n")).toBeTruthy();
    expect(draftProblem("x".repeat(MAX_OPS_TEXT))).toBeNull();
    expect(draftProblem("x".repeat(MAX_OPS_TEXT + 1))).toMatch(/2,001/);
  });
  it("explains the booking-claim warning and passes unknown warnings through", () => {
    expect(warningText("booking_claim_without_confirmed_op")).toMatch(/no write-back has succeeded/);
    expect(warningText("new_thing")).toBe("Server warning: new thing.");
  });
  it("marks only agent/ops messages with delivered: false", () => {
    expect(undeliveredNote({ role: "ops", delivered: false })).toMatch(/not delivered/);
    expect(undeliveredNote({ role: "agent", delivered: false })).toMatch(/not delivered/);
    expect(undeliveredNote({ role: "ops", delivered: true })).toBeNull();
    expect(undeliveredNote({ role: "customer", delivered: true })).toBeNull();
    expect(undeliveredNote({ role: "system", delivered: false })).toBeNull();
  });
  it("confirm copy names the AWB and the consequence", () => {
    expect(confirmCopy("takeover", "DLV1").title).toContain("DLV1");
    expect(confirmCopy("hand_back", "DLV1").body).toMatch(/confirm-back/);
  });
});
