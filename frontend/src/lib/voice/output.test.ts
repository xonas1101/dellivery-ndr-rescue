import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { C8_3_TURN, C8_6_REMIND } from "../api/demoFixtures";
import { mergeMessages } from "../demoChat";
import type { Language, Message } from "../types";
import { cleanForSpeech } from "./clean";
import { OUTPUT_NOTES, VOICE_WAIT_MS, createSpeaker, messagesToSpeak, pickVoice, speechLang, turnLanguage } from "./output";
import { FakeSynth, makeUtterance, message, voice, type FakeUtterance } from "./testFakes";

beforeEach(() => void vi.useFakeTimers());
afterEach(() => void vi.useRealTimers());

const ALL = [voice("en-IN"), voice("hi-IN"), voice("ta-IN")];

function setup(voices = ALL) {
  const synth = new FakeSynth(voices);
  const notes: (string | null)[] = [];
  const speaking: boolean[] = [];
  const speaker = createSpeaker<FakeUtterance>({ synth, makeUtterance, onSpeaking: (s) => speaking.push(s), onNote: (n) => notes.push(n) });
  // What the chat does on every change of its message list.
  let prev: Message[] = [];
  const show = (next: Message[], on = true, conversation: Language = "en") => {
    speaker.speak(messagesToSpeak(prev, next, on), conversation);
    prev = next;
  };
  return { synth, notes, speaking, speaker, show };
}

describe("messagesToSpeak", () => {
  const history = [message(1, "hello"), message(2, "hi", "en", "customer")];
  it("nothing on first load, nothing while voice is off", () => {
    expect(messagesToSpeak([], history, true)).toEqual([]);
    expect(messagesToSpeak(history, [...history, message(3, "new")], false)).toEqual([]);
  });
  it("the opening message of a chat just created, but not its history once the customer has answered", () => {
    const opening = message(1, "hello");
    expect(messagesToSpeak([], [opening], true, true)).toEqual([opening]);
    expect(messagesToSpeak([], [opening], false, true)).toEqual([]);
    expect(messagesToSpeak([], history, true, true)).toEqual([]);
  });
  it("only new agent messages", () => {
    const next = [...history, message(3, "customer", "en", "customer"), message(4, "desk", "en", "ops"), message(5, "note", "en", "system"), message(6, "agent")];
    expect(messagesToSpeak(history, next, true).map((m) => m.id)).toEqual([6]);
  });
  it("a repeated id counts once", () => {
    const m = message(3, "agent");
    expect(messagesToSpeak(history, [...history, m, m], true)).toEqual([m]);
    expect(messagesToSpeak([...history, m], [...history, { ...m }], true)).toEqual([]);
  });
});

describe("speaking replies", () => {
  it.each<[Language, string, string]>([
    ["en", "en-IN", "Thu 24 Dec, morning. Is that right?"],
    ["hi", "hi-IN", "गुरु, 24 दिसंबर, सुबह। सही है?"],
    ["ta", "ta-IN", "வியாழன், 24 டிசம்பர், காலை. சரியா?"],
  ])("%s: one utterance in %s with an on-device voice", (language, lang, text) => {
    const t = setup([voice("en-IN", false), voice("hi-IN", false), voice("ta-IN", false), ...ALL]);
    t.show([message(1, "old", language)]);
    t.show([message(1, "old", language), message(2, `${text} 👍`, language)]);
    expect(t.synth.spoken).toHaveLength(1);
    expect(t.synth.spoken[0]).toMatchObject({ lang });
    expect(t.synth.spoken[0]!.text).toBe(cleanForSpeech(`${text} 👍`, language));
    expect(t.synth.spoken[0]!.voice).toMatchObject({ lang, localService: true });
  });
  it("hinglish: a Hindi voice gets Hindi script", () => {
    const t = setup();
    t.show([message(1, "old", "hinglish")]);
    t.show([message(1, "old", "hinglish"), message(2, "Budhvaar, 23 Dec, shaam. Sahi hai?", "hinglish")]);
    expect(t.synth.spoken).toHaveLength(1);
    expect(t.synth.spoken[0]).toMatchObject({ lang: "hi-IN", text: "बुधवार, 23 दिसंबर, शाम. सही है?", voice: { lang: "hi-IN", localService: true } });
    expect(t.notes.at(-1)).toBeNull();
  });
  it("hinglish: with no on-device Hindi voice, the Indian English one with English day names, and a note", () => {
    const t = setup([voice("en-IN"), voice("hi-IN", false)]);
    t.show([message(1, "old", "hinglish")]);
    t.show([message(1, "old", "hinglish"), message(2, "Budhvaar, 23 Dec, shaam. Sahi hai?", "hinglish")]);
    expect(t.synth.spoken[0]).toMatchObject({ lang: "en-IN", text: "Wednesday, 23 December, shaam. Sahi hai?", voice: { lang: "en-IN" } });
    expect(t.notes.at(-1)).toBe(OUTPUT_NOTES.hinglish);
  });
  it("only an online voice for the language: not spoken, and a note", () => {
    const t = setup([voice("ta-IN", false), voice("en-IN")]);
    t.show([message(1, "old")]);
    t.show([message(1, "old"), message(2, "வணக்கம்", "ta")]);
    vi.advanceTimersByTime(VOICE_WAIT_MS);
    expect(t.synth.spoken).toHaveLength(0);
    expect(t.notes.at(-1)).toBe(OUTPUT_NOTES.noVoice);
  });
  it("voice off: never", () => {
    const t = setup();
    t.show([message(1, "old")], false);
    t.show([message(1, "old"), message(2, "new")], false);
    t.show([message(1, "old"), message(2, "new")], true); // turned on later: 2 is history now
    expect(t.synth.spoken).toHaveLength(0);
  });
  it("voices that load late: the reply waits for voiceschanged, with no early note", () => {
    const t = setup([]);
    t.show([message(1, "old")]);
    t.show([message(1, "old"), message(2, "new")]);
    vi.advanceTimersByTime(VOICE_WAIT_MS - 100);
    expect(t.synth.spoken).toHaveLength(0);
    t.synth.addVoices(...ALL);
    expect(t.synth.spoken.map((u) => u.text)).toEqual(["new"]);
    vi.advanceTimersByTime(10 * VOICE_WAIT_MS);
    expect(t.synth.spoken).toHaveLength(1);
    expect(t.notes.filter(Boolean)).toEqual([]);
  });
  it("the same id in the C8.3 answer and then on the C7 stream is spoken once", () => {
    const t = setup();
    const history = [message(500, "old", "hi")];
    t.show(history);
    const afterPost = mergeMessages(history, C8_3_TURN.messages);
    t.show(afterPost);
    t.show(mergeMessages(afterPost, structuredClone(C8_3_TURN.messages)));
    t.speaker.speak(C8_3_TURN.messages, "hi"); // even when handed over again
    expect(t.synth.spoken).toHaveLength(1);
    expect(t.synth.spoken[0]).toMatchObject({ lang: "hi-IN", text: C8_3_TURN.messages[0]!.text });
  });
  it("the server's reminder is spoken once", () => {
    const t = setup();
    const history = [message(500, "old")];
    t.show(history);
    t.show(mergeMessages(history, C8_6_REMIND.messages));
    t.show(mergeMessages(history, C8_6_REMIND.messages));
    expect(t.synth.spoken.map((u) => u.text)).toEqual([cleanForSpeech(C8_6_REMIND.messages[0]!.text, "en")]);
  });
  it("uses the message's language, not the conversation's; the conversation's when it has none", () => {
    const t = setup();
    t.show([message(1, "old")], true, "en");
    t.show([message(1, "old"), message(2, "नमस्ते", "hi")], true, "en");
    t.show([message(1, "old"), message(2, "नमस्ते", "hi"), message(3, "வணக்கம்", null)], true, "ta");
    expect(t.synth.spoken.map((u) => u.lang)).toEqual(["hi-IN", "ta-IN"]);
  });
});

describe("speaking state, stop and hold", () => {
  it("is speaking from the hand-over to the end of the last utterance", () => {
    const t = setup();
    t.speaker.speak([message(1, "a"), message(2, "b")], "en");
    expect(t.speaker.isSpeaking()).toBe(true);
    t.synth.finish(t.synth.spoken[0]);
    expect(t.speaker.isSpeaking()).toBe(true);
    t.synth.finish(t.synth.spoken[1]);
    expect(t.speaking).toEqual([true, false]);
  });
  it("stop cancels, forgets what was waiting, and ignores the old utterance's late end", () => {
    const t = setup();
    t.speaker.speak([message(1, "a")], "en");
    const old = t.synth.spoken[0]!;
    t.speaker.stop();
    expect(t.synth.log.at(-1)).toBe("cancel");
    expect(t.speaker.isSpeaking()).toBe(false);
    t.speaker.speak([message(2, "b")], "en");
    old.onend?.({} as SpeechSynthesisEvent);
    expect(t.speaker.isSpeaking()).toBe(true);
  });
  it("a reply that arrives while the microphone is on waits until it is off", () => {
    const t = setup();
    t.speaker.hold(true);
    t.speaker.speak([message(1, "a")], "en");
    expect(t.synth.spoken).toHaveLength(0);
    t.speaker.hold(false);
    expect(t.synth.spoken).toHaveLength(1);
  });
  it("a speech error is shown; our own cancel is not an error", () => {
    const t = setup();
    t.speaker.speak([message(1, "a")], "en");
    t.synth.spoken[0]!.onerror?.({ error: "synthesis-failed" } as SpeechSynthesisErrorEvent);
    expect(t.notes.at(-1)).toBe(OUTPUT_NOTES.failed);
    expect(t.speaker.isSpeaking()).toBe(false);
  });
  it("nothing after dispose, even when voices arrive", () => {
    const t = setup([]);
    t.speaker.speak([message(1, "a")], "en");
    t.speaker.dispose();
    t.synth.addVoices(...ALL);
    vi.advanceTimersByTime(10 * VOICE_WAIT_MS);
    expect(t.synth.spoken).toHaveLength(0);
    expect(t.notes.filter(Boolean)).toEqual([]);
  });
});

describe("voice check when replies are turned on", () => {
  it("says at once that the language has no on-device voice, and takes it back when one appears", () => {
    const t = setup([voice("en-IN")]);
    t.speaker.check("ta");
    vi.advanceTimersByTime(VOICE_WAIT_MS);
    expect(t.notes.at(-1)).toBe(OUTPUT_NOTES.noVoice);
    t.synth.addVoices(voice("ta-IN"));
    expect(t.notes.at(-1)).toBeNull();
    expect(t.synth.spoken).toHaveLength(0);
  });
});

describe("languages and voices", () => {
  it("maps the four languages", () => {
    expect((["en", "hinglish", "hi", "ta"] as const).map(speechLang)).toEqual(["en-IN", "en-IN", "hi-IN", "ta-IN"]);
  });
  it("the microphone follows the latest agent message, else the conversation", () => {
    const list = [message(1, "a", "en"), message(2, "b", "hi"), message(3, "c", "ta", "customer"), message(4, "d", null, "ops")];
    expect(turnLanguage(list, "en")).toBe("hi");
    expect(turnLanguage([], "ta")).toBe("ta");
    expect(turnLanguage([message(1, "a", null)], "hinglish")).toBe("hinglish");
  });
  it("prefers the exact locale, accepts another accent of the language, never an online voice", () => {
    expect(pickVoice([voice("en-US"), voice("en_IN")], "en")!.lang).toBe("en_IN");
    expect(pickVoice([voice("en-IN", false), voice("en-US")], "en")!.lang).toBe("en-US");
    expect(pickVoice([voice("hi-IN", false)], "hi")).toBeNull();
    expect(pickVoice([voice("te-IN")], "ta")).toBeNull();
  });
  it("Hinglish needs an Indian English voice: another accent would garble it", () => {
    expect(pickVoice([voice("en-US")], "hinglish")).toBeNull();
    expect(pickVoice([voice("en-US"), voice("en-IN")], "hinglish")!.lang).toBe("en-IN");
  });
});
