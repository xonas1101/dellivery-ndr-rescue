import { beforeEach, describe, expect, it, vi } from "vitest";
import { DEMO_BASE, HttpDemoApi, buildSendPayload } from "../api/demo";
import { C8_3_TURN } from "../api/demoFixtures";
import { runTurn } from "../demoChat";
import { INPUT_NOTES, createVoiceInput, joinDraft, recogniserClass, type MicState } from "./input";
import { FakeRecogniser, FakeSynth } from "./testFakes";

// The real builder behind a spy, so the tests can see that both ways of sending use it.
vi.mock("../api/demo", async (original) => {
  const real = await original<typeof import("../api/demo")>();
  return { ...real, buildSendPayload: vi.fn(real.buildSendPayload) };
});
beforeEach(() => vi.mocked(buildSendPayload).mockClear());

const ID = "0b7e9d4c-2a1f-4c3e-9d8b-7a6f5e4d3c2b";

function setup(typed = "") {
  const log: string[] = [];
  const rec = new FakeRecogniser(log);
  const synth = new FakeSynth([], log);
  let draft = typed;
  const setDraft = vi.fn((update: (d: string) => string) => {
    draft = update(draft);
  });
  const states: MicState[] = [];
  const interim: string[] = [];
  const notes: (string | null)[] = [];
  let speaking = false;
  const input = createVoiceInput({
    recogniser: rec,
    setDraft,
    synth,
    isSpeaking: () => speaking,
    onState: (s) => states.push(s),
    onInterim: (t) => interim.push(t),
    onNote: (n) => notes.push(n),
  });
  // The composer's Send: the only thing in these tests that sends.
  const fetch = vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify(C8_3_TURN), { status: 200 }));
  const send = (text: string) =>
    runTurn({
      api: new HttpDemoApi({ fetch }),
      conversationId: ID,
      text,
      localId: 1,
      afterId: 0,
      now: () => 0,
      dispatch: () => undefined,
      onMessages: () => undefined,
      refresh: async () => undefined,
    });
  return { log, rec, synth, input, setDraft, states, interim, notes, fetch, send, draft: () => draft, setSpeaking: (v: boolean) => (speaking = v) };
}

describe("a transcript fills the draft and never sends (F1)", () => {
  it("replaces an empty draft; 0 sends until Send, then exactly 1 with the shared payload", async () => {
    const t = setup();
    expect(t.input.start("hi-IN")).toBe(true);
    t.rec.say("हाँ, गुरुवार सुबह");
    await new Promise((r) => setTimeout(r, 0));
    expect(t.setDraft).toHaveBeenCalledTimes(1);
    expect(t.draft()).toBe("हाँ, गुरुवार सुबह");
    expect(buildSendPayload).not.toHaveBeenCalled();
    expect(t.fetch).not.toHaveBeenCalled();

    await t.send(t.draft());
    expect(buildSendPayload).toHaveBeenCalledTimes(1);
    expect(t.fetch).toHaveBeenCalledTimes(1);
    const [url, init] = t.fetch.mock.calls[0]!;
    expect(url).toBe(`${DEMO_BASE}/conversations/${ID}/messages`);
    expect(init!.method).toBe("POST");
    expect(JSON.parse(init!.body as string)).toEqual(buildSendPayload(t.draft()));
    expect(JSON.parse(init!.body as string)).toEqual({ text: "हाँ, गुरुवार सुबह" });
  });
  it("typed text goes through the same builder and request", async () => {
    const t = setup("yes");
    await t.send(t.draft());
    expect(buildSendPayload).toHaveBeenCalledExactlyOnceWith("yes");
    expect(JSON.parse(t.fetch.mock.calls[0]![1]!.body as string)).toEqual({ text: "yes" });
  });
  it("appends to a typed draft with one space", () => {
    const t = setup("abc");
    t.input.start("en-IN");
    t.rec.say("xyz");
    expect(t.draft()).toBe("abc xyz");
    expect(joinDraft("abc  ", " xyz ")).toBe("abc xyz");
    expect(joinDraft("   ", "xyz")).toBe("xyz");
    expect(joinDraft("abc", "  ")).toBe("abc");
  });
  it("interim results are shown, never put in the draft, and clear at the end", () => {
    const t = setup("abc");
    t.input.start("en-IN");
    t.rec.hear("tomor", false);
    t.rec.hear("tomorrow", false);
    expect(t.interim).toEqual(["tomor", "tomorrow"]);
    expect(t.setDraft).not.toHaveBeenCalled();
    t.rec.say("tomorrow morning");
    expect(t.interim.at(-1)).toBe("");
    expect(t.draft()).toBe("abc tomorrow morning");
    expect(t.fetch).not.toHaveBeenCalled();
  });
  it("a second final result of one session is ignored (Android repeats them)", () => {
    const t = setup();
    t.input.start("en-IN");
    t.rec.hear("yes", true);
    t.rec.hear("yes please", true);
    expect(t.draft()).toBe("yes");
  });
  it("after cancel or dispose, a late result changes nothing", () => {
    for (const end of ["cancel", "dispose"] as const) {
      const t = setup();
      t.input.start("en-IN");
      t.input[end]();
      t.rec.say("late");
      expect(t.log).toContain("abort");
      expect(t.setDraft).not.toHaveBeenCalled();
    }
  });
  it("stop keeps the result that comes after it", () => {
    const t = setup();
    t.input.start("en-IN");
    t.input.stop();
    expect(t.states.at(-1)).toBe("stopping");
    t.rec.say("evening");
    expect(t.draft()).toBe("evening");
    expect(t.states.at(-1)).toBe("off");
  });
});

describe("starting the microphone", () => {
  it("one utterance at a time, with interim results, in the asked language; speech is cancelled first", () => {
    const t = setup();
    t.input.start("ta-IN");
    expect(t.log).toEqual(["cancel", "start"]);
    expect(t.rec).toMatchObject({ lang: "ta-IN", continuous: false, interimResults: true });
  });
  it("refuses while a reply is being spoken", () => {
    const t = setup();
    t.synth.speaking = true;
    expect(t.input.start("en-IN")).toBe(false);
    t.synth.speaking = false;
    t.synth.pending = true;
    expect(t.input.start("en-IN")).toBe(false);
    t.synth.pending = false;
    t.setSpeaking(true);
    expect(t.input.start("en-IN")).toBe(false);
    expect(t.log).toEqual([]);
    expect(t.notes.at(-1)).toBe(INPUT_NOTES.speaking);
  });
  it("does not start twice, and can start again after it ended", () => {
    const t = setup();
    t.input.start("en-IN");
    expect(t.input.start("en-IN")).toBe(false);
    t.rec.say("one");
    expect(t.input.start("en-IN")).toBe(true);
  });
});

describe("failures leave typing working", () => {
  it("microphone permission refused: a message, no draft change, and typed text still sends", async () => {
    const t = setup("typed");
    t.input.start("en-IN");
    t.rec.fail("not-allowed");
    expect(t.notes.at(-1)).toBe(INPUT_NOTES["not-allowed"]);
    expect(t.states.at(-1)).toBe("off");
    expect(t.draft()).toBe("typed");
    await t.send(t.draft());
    expect(buildSendPayload).toHaveBeenCalledExactlyOnceWith("typed");
    expect(t.fetch).toHaveBeenCalledTimes(1);
  });
  it.each(["no-speech", "audio-capture", "network", "language-not-supported", "something-new"])("%s has a message", (code) => {
    const t = setup();
    t.input.start("en-IN");
    t.rec.fail(code);
    expect(t.notes.at(-1)).toMatch(/type/i);
  });
  it("an end without any result says so", () => {
    const t = setup();
    t.input.start("en-IN");
    t.rec.onend?.();
    expect(t.notes.at(-1)).toBe(INPUT_NOTES["no-speech"]);
  });
  it("a throwing start() is reported, not thrown", () => {
    const t = setup();
    t.rec.start = () => {
      throw new Error("InvalidStateError");
    };
    expect(t.input.start("en-IN")).toBe(false);
    expect(t.states.at(-1)).toBe("off");
    expect(t.notes.at(-1)).toBe(INPUT_NOTES.other);
  });
});

describe("recogniser lookup", () => {
  it("takes the standard name, then the prefixed one, else none", () => {
    class A extends FakeRecogniser {}
    class B extends FakeRecogniser {}
    expect(recogniserClass({ SpeechRecognition: A, webkitSpeechRecognition: B })).toBe(A);
    expect(recogniserClass({ webkitSpeechRecognition: B })).toBe(B);
    expect(recogniserClass({})).toBeNull();
    expect(recogniserClass(undefined)).toBeNull();
  });
});
