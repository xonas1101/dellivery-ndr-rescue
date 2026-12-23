// Takeover, hand-back and the ops composer (F-03): what the desk may do on a conversation,
// and how each C6.2 error from C6.5/C6.7 is explained. Pure functions, unit-tested; the
// components only render what these return.

import { ApiError, isUncertain } from "./api/client";
import type { ControlResponse, ConversationDetail, Message } from "./types";
import type { Bundle } from "./liveApply";

export type DeskAction = "takeover" | "hand_back" | "send";

/** C6.5: text is 1–2,000 characters and not only whitespace. */
export const MAX_OPS_TEXT = 2000;

export interface DeskView {
  /** `eval` conversation: no buttons, no composer (C6.1). */
  readOnly: boolean;
  /** Who holds the conversation, or null. A paused row with a null holder counts as nobody's. */
  holder: string | null;
  /** The agent is paused (a human holds it, or nobody after a null-holder pause). */
  paused: boolean;
  /** Known to be held by someone other than this desk user. */
  heldByOther: boolean;
  canTakeOver: boolean;
  canHandBack: boolean;
  /** `hidden` unless the conversation is taken over. */
  composer: "hidden" | "enabled" | "disabled";
  /** One line under the actions saying why things are as they are. */
  note: string;
  /** An OptOut row exists: the server will refuse a send (409 `opted_out`). */
  optedOut: boolean;
}

/**
 * What the desk may do. `deskUser` is the Basic user name, learnt from this session's own
 * takeover response or sent message (no contract endpoint returns it); null when unknown,
 * in which case the server decides and a 409 `taken_over_by_other` is explained.
 */
export function deskView(
  d: Pick<ConversationDetail, "channel" | "state" | "agent_paused" | "taken_over_by" | "opted_out">,
  deskUser: string | null,
  /** Holders a 409 `taken_over_by_other` has shown are not this desk user. */
  notMe: readonly string[] = [],
): DeskView {
  const holder = d.agent_paused ? d.taken_over_by : null;
  const base = { holder, paused: d.agent_paused, optedOut: d.opted_out };
  if (d.channel === "eval") {
    return {
      ...base,
      readOnly: true,
      heldByOther: false,
      canTakeOver: false,
      canHandBack: false,
      composer: "hidden",
      note: "Organiser test conversation: read-only for the desk. The agent answers the organiser's hooks.",
    };
  }
  const heldByOther = !!holder && ((deskUser != null && holder !== deskUser) || notMe.includes(holder));
  if (d.agent_paused) {
    if (heldByOther) {
      return {
        ...base,
        readOnly: false,
        heldByOther,
        canTakeOver: false,
        canHandBack: false,
        composer: "hidden",
        note: `${holder} holds this conversation. Only they can reply or hand it back.`,
      };
    }
    const closed = d.state === "CLOSED";
    return {
      ...base,
      readOnly: false,
      heldByOther: false,
      canTakeOver: false,
      canHandBack: true,
      composer: closed ? "disabled" : "enabled",
      note: closed
        ? "The conversation is closed, so nothing more can be sent. Hand it back to release it."
        : d.opted_out
          ? "The customer opted out. The server will refuse any message."
          : holder && deskUser == null
            ? `Held by ${holder}. The agent is paused; only ${holder} can reply or hand back.`
            : "The agent is paused. Your replies go to the customer; hand back when you are done.",
    };
  }
  if (d.state === "CLOSED") {
    return {
      ...base,
      readOnly: false,
      heldByOther: false,
      canTakeOver: false,
      canHandBack: false,
      composer: "hidden",
      note: "This conversation is closed. Nothing more is sent to the customer.",
    };
  }
  return {
    ...base,
    readOnly: false,
    heldByOther: false,
    canTakeOver: true,
    canHandBack: false,
    composer: "hidden",
    note: d.opted_out
      ? "The customer opted out: you can take over to pause the agent, but no message can be sent."
      : d.state === "HANDOFF"
        ? "Waiting for the desk. Take over to reply; the agent pauses while you hold it."
        : "The agent is replying. Take over to pause it and reply yourself.",
  };
}

/** Plain wording for the confirm dialog. */
export function confirmCopy(action: "takeover" | "hand_back", awb: string): { title: string; body: string; confirm: string } {
  if (action === "takeover")
    return {
      title: `Take over ${awb}?`,
      body: "The agent stops replying to this customer until you hand back. Customer messages still arrive here. Write-backs already queued keep running.",
      confirm: "Take over",
    };
  return {
    title: `Hand ${awb} back to the agent?`,
    body: "The agent resumes on the customer's next message. Any confirm-back from before your takeover is dropped, so the agent asks again before it writes anything.",
    confirm: "Hand back",
  };
}

export interface DeskError {
  code: string | null;
  /** Short headline. */
  title: string;
  /** What happened and what to do. */
  body: string;
  /** Seconds to wait before retrying (503 `conversation_busy`, 429), or null. */
  retryAfterS: number | null;
  /** 500 `internal_error` reference, for the log. */
  errorId: string | null;
  /** 422 `promise_blocked` reasons, as labels. */
  reasons: string[];
  /** The server refused the send, so nothing was stored or sent. False when that is unknown. */
  nothingSent: boolean;
  /** Keep the composer draft (true for every send error: the desk rewrites or retries). */
  keepDraft: boolean;
  /** The conversation changed under us: reload it from the server. */
  reload: boolean;
  /** 409 `taken_over_by_other`: who holds it. */
  holder: string | null;
  /** Retrying the same action can work. */
  retryable: boolean;
}

const REASON_LABEL: Record<string, string> = {
  discount: "discount",
  percent_off: "percentage off",
  amount_off: "amount off",
  refund: "refund",
  money_back: "money back",
  cashback: "cashback",
  coupon: "coupon or voucher",
  free: "something free",
  free_delivery: "free delivery",
  waive: "waived charge",
  waiver_en: "waived charge",
  waiver_hinglish: "waived charge",
  waiver_hi: "waived charge",
  waiver_ta: "waived charge",
  on_us: "\u201con us\u201d",
  no_pay_en: "no payment needed",
  compensation: "compensation",
  price_cut: "price cut",
  amount_less: "lower amount",
  credit: "credit",
};

/** Promise-guard reason code to a label; unknown codes are shown with underscores as spaces. */
export function reasonLabel(code: string): string {
  return REASON_LABEL[code] ?? code.replace(/_/g, " ");
}

const ACTION_NAME: Record<DeskAction, string> = { takeover: "Take over", hand_back: "Hand back", send: "Message" };

/** Why the outcome is unknown, as the start of a sentence. */
function unknownBecause(e: ApiError | null): string {
  if (e?.code === "internal_error") return "The server hit an error";
  if (e?.code === "bad_response") return "The console API sent an answer that cannot be read";
  if (e?.status != null) return `The console API answered ${e.status}`;
  return "The console API did not answer";
}

/** Explains a failed takeover, hand-back or send. Every branch is in desk.test.ts. */
export function describeDeskError(action: DeskAction, err: unknown): DeskError {
  const e = err instanceof ApiError ? err : null;
  const code = e?.code ?? null;
  const send = action === "send";
  const out: DeskError = {
    code,
    title: send ? "Not sent." : `${ACTION_NAME[action]} did not go through.`,
    body: e?.message ?? "Something went wrong in the console.",
    retryAfterS: e?.retryAfter ?? null,
    errorId: e?.extras.error_id ?? null,
    reasons: [],
    nothingSent: send,
    keepDraft: send,
    reload: false,
    holder: null,
    retryable: false,
  };
  // Wrapped, so an error that is not ours counts as "no usable answer".
  if (send && isUncertain(e ?? new ApiError("", null)))
    return {
      ...out,
      title: "Not confirmed.",
      retryable: true,
      reload: true,
      nothingSent: false,
      body: `${unknownBecause(e)}, so the message may or may not have been stored. The thread is reloaded from the server; check it before sending again.`,
    };
  switch (code) {
    case "conversation_busy":
      return {
        ...out,
        retryAfterS: e?.retryAfter ?? 5,
        retryable: true,
        body: `The conversation is being updated by the agent or the retry job. Nothing changed. Try again in ${e?.retryAfter ?? 5} s.`,
      };
    case "taken_over_by_other": {
      const holder = e?.extras.taken_over_by ?? null;
      return { ...out, holder, reload: true, body: `${holder ?? "Someone else"} holds this conversation, so nothing changed.` };
    }
    case "not_taken_over":
      return {
        ...out,
        reload: true,
        body: send
          ? "The conversation is no longer taken over (it was handed back), so nothing was sent. Take over again to reply."
          : "The conversation is not taken over any more, so there is nothing to hand back.",
      };
    case "conversation_closed":
      return {
        ...out,
        reload: true,
        body: send ? "The conversation is closed, so nothing was sent." : "The conversation is closed, so it cannot be taken over.",
      };
    case "eval_conversation_read_only":
      return { ...out, reload: true, body: "Organiser test conversations are read-only. Nothing changed." };
    case "opted_out":
      return {
        ...out,
        title: "Not sent: the customer opted out.",
        body: "The customer asked for no more messages. Nothing was sent or stored.",
      };
    case "promise_blocked": {
      const reasons = (e?.extras.reasons ?? []).map(reasonLabel);
      return {
        ...out,
        title: "Not sent: the message makes a promise the desk cannot make.",
        reasons,
        body: "No discounts, refunds, waivers or free delivery, ever. Rewrite the message; your draft is kept.",
      };
    }
    case "invalid_request":
      return { ...out, body: `Messages need 1 to ${MAX_OPS_TEXT.toLocaleString("en-IN")} characters. Nothing was sent.` };
    case "internal_error":
      return {
        ...out,
        retryable: true,
        body:
          action === "hand_back"
            ? "The server rolled the hand-back back: you still hold the conversation and the agent stays paused. Try again."
            : "The server hit an error and nothing changed. Try again.",
      };
    case "too_many_auth_failures":
      return { ...out, retryable: false };
    default:
      if (e && isUncertain(e))
        return {
          ...out,
          title: `${ACTION_NAME[action]} not confirmed.`,
          retryable: true,
          reload: true,
          body: `${unknownBecause(e)}. The conversation is reloaded from the server; check who holds it before trying again.`,
        };
      return out;
  }
}

/** Server reply to takeover/hand-back, applied to the open detail at once (then reconciled). */
export function applyControl(d: ConversationDetail, r: ControlResponse): ConversationDetail {
  if (r.id !== d.id) return d;
  return { ...d, state: r.state, agent_paused: r.agent_paused, taken_over_by: r.taken_over_by, needs_human: r.needs_human };
}

/** Adds the stored ops message from a 201 send, unless the stream got it first. */
export function addSentMessage(b: Bundle, m: Message): Bundle {
  if (b.messages.some((x) => x.id === m.id)) return b;
  return { ...b, messages: [...b.messages, m].sort((x, y) => x.id - y.id) };
}

/**
 * Reconciles the open conversation with a fresh server read: the detail is the server's,
 * and rows are the union by id (fresh wins), so a live row that arrived between the read
 * and its answer is never lost.
 */
export function reconcileBundle(cur: Bundle, fresh: Bundle): Bundle {
  if (cur.detail.id !== fresh.detail.id) return fresh;
  const union = <T extends { id: number }>(a: T[], b: T[]) => {
    const m = new Map<number, T>();
    for (const x of a) m.set(x.id, x);
    for (const x of b) m.set(x.id, x);
    return [...m.values()].sort((x, y) => x.id - y.id);
  };
  return { detail: fresh.detail, messages: union(cur.messages, fresh.messages), timeline: union(cur.timeline, fresh.timeline) };
}

/**
 * Applies a full re-read of the conversation. Rows are a union, so an answer that lands late
 * never removes newer ones; `outdated` (see `createReadOrder`) also keeps the shown detail.
 */
export function mergeRefresh(cur: Bundle | null, fresh: Bundle, outdated: boolean): Bundle {
  if (!cur || cur.detail.id !== fresh.detail.id) return fresh;
  return reconcileBundle(cur, outdated ? { ...fresh, detail: cur.detail } : fresh);
}

/** Applies a read of the detail, with or without its rows, to the same open conversation only. */
export function applyRead(cur: Bundle | null, read: Pick<Bundle, "detail"> & Partial<Bundle>, outdated: boolean): Bundle | null {
  if (!cur || cur.detail.id !== read.detail.id) return cur;
  return mergeRefresh(cur, { messages: [], timeline: [], ...read }, outdated);
}

/** Which of several overlapping detail reads is the newest. */
export interface ReadOrder {
  /** Call when a read starts; pass the number to `land` when it answers. */
  begin(): number;
  /** True when something newer is already shown, so this read's detail is outdated. */
  land(seq: number): boolean;
  /** Something newer than every read started so far is now shown (an action's own answer). */
  supersede(): void;
}

export function createReadOrder(): ReadOrder {
  let last = 0;
  let shown = 0;
  return {
    begin: () => ++last,
    land(seq) {
      if (seq < shown) return true;
      shown = seq;
      return false;
    },
    supersede: () => void (shown = ++last),
  };
}

/** Composer validation before sending (the server re-checks). */
export function draftProblem(text: string): string | null {
  if (!text.trim()) return "Write a message first.";
  if (text.length > MAX_OPS_TEXT) return `Keep it under ${MAX_OPS_TEXT.toLocaleString("en-IN")} characters (${text.length.toLocaleString("en-IN")} now).`;
  return null;
}

/** C6.5 `warnings` codes to desk wording. Unknown codes are shown as they are. */
export function warningText(code: string): string {
  if (code === "booking_claim_without_confirmed_op")
    return "Check this message: it reads like a booking or change was made, but no write-back has succeeded on this conversation. Follow up so the customer is not misled.";
  return `Server warning: ${code.replace(/_/g, " ")}.`;
}

/** Why an agent or ops message shows "not delivered" (C6.5 `delivered: false`). */
export function undeliveredNote(m: Pick<Message, "role" | "delivered">): string | null {
  if (m.delivered || m.role === "customer" || m.role === "system") return null;
  return "Stored here, not delivered: this conversation has no live customer channel.";
}

// ---- Flow state for one open conversation ------------------------------------------------

export interface SentNotice {
  messageId: number;
  delivered: boolean;
  warnings: string[];
}

export interface DeskState {
  /** The open conversation; results for any other one are ignored. */
  conversationId: string | null;
  /** The confirm dialog is open for this action. */
  confirming: "takeover" | "hand_back" | null;
  /** A request is in flight; buttons are disabled and nothing is shown as done yet. */
  pending: DeskAction | null;
  error: { action: DeskAction; info: DeskError; retryAt: number | null } | null;
  /** Result of the last successful send (delivery and server warnings). */
  sent: SentNotice | null;
  /** The Basic user name, once a server response has told us (takeover or send). */
  deskUser: string | null;
  /** Holders the server said are someone else (409 `taken_over_by_other`). */
  notMe: string[];
}

export const INITIAL_DESK: DeskState = { conversationId: null, confirming: null, pending: null, error: null, sent: null, deskUser: null, notMe: [] };

export type DeskEvent =
  | { type: "ask"; action: "takeover" | "hand_back" }
  | { type: "cancel" }
  | { type: "start"; conversationId: string; action: DeskAction }
  | { type: "control_ok"; conversationId: string; action: "takeover" | "hand_back"; response: ControlResponse }
  | { type: "send_ok"; conversationId: string; message: Message; delivered: boolean; warnings: string[] }
  | { type: "fail"; conversationId: string; action: DeskAction; info: DeskError; now: number }
  | { type: "dismiss" }
  /** Another conversation was opened: flow state is per conversation, the user name is not. */
  | { type: "switch"; conversationId: string | null };

export function deskReducer(s: DeskState, e: DeskEvent): DeskState {
  if (e.type !== "switch" && "conversationId" in e && e.conversationId !== s.conversationId) return s;
  switch (e.type) {
    case "ask":
      return s.pending ? s : { ...s, confirming: e.action, error: null };
    case "cancel":
      return { ...s, confirming: null };
    case "start":
      if (s.pending) return s;
      return { ...s, confirming: null, pending: e.action, error: null, sent: e.action === "send" ? null : s.sent };
    case "control_ok":
      return {
        ...s,
        pending: null,
        error: null,
        sent: null,
        deskUser: e.action === "takeover" && e.response.taken_over_by ? e.response.taken_over_by : s.deskUser,
      };
    case "send_ok":
      return {
        ...s,
        pending: null,
        error: null,
        sent: { messageId: e.message.id, delivered: e.delivered, warnings: e.warnings },
        deskUser: e.message.author ?? s.deskUser,
      };
    case "fail":
      return {
        ...s,
        notMe: e.info.holder && !s.notMe.includes(e.info.holder) ? [...s.notMe, e.info.holder] : s.notMe,
        pending: null,
        error: { action: e.action, info: e.info, retryAt: e.info.retryAfterS != null ? e.now + e.info.retryAfterS * 1000 : null },
      };
    case "dismiss":
      return { ...s, error: null, sent: null };
    case "switch":
      return { ...INITIAL_DESK, conversationId: e.conversationId, deskUser: s.deskUser, notMe: s.notMe };
    default:
      return s;
  }
}
