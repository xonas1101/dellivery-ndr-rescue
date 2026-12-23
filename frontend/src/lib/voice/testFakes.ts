import type { Language, Message } from "../types";
import type { SpeechRecogniser } from "./speech";

// Hand-written fakes of the browser speech objects, for the voice tests only.

export class FakeRecogniser implements SpeechRecogniser {
  lang = "";
  continuous = true;
  interimResults = false;
  onstart: SpeechRecogniser["onstart"] = null;
  onresult: SpeechRecogniser["onresult"] = null;
  onerror: SpeechRecogniser["onerror"] = null;
  onend: SpeechRecogniser["onend"] = null;
  constructor(readonly log: string[] = []) {}
  start() {
    this.log.push("start");
    this.onstart?.();
  }
  stop() {
    this.log.push("stop");
  }
  abort() {
    this.log.push("abort");
  }
  hear(transcript: string, isFinal: boolean) {
    this.onresult?.({ resultIndex: 0, results: [Object.assign([{ transcript }], { isFinal })] });
  }
  /** A final result and the end of the session, as the browser sends them. */
  say(transcript: string) {
    this.hear(transcript, true);
    this.onend?.();
  }
  fail(error: string) {
    this.onerror?.({ error });
    this.onend?.();
  }
}

export interface FakeUtterance {
  text: string;
  lang: string;
  voice: SpeechSynthesisVoice | null;
  onend: ((e: SpeechSynthesisEvent) => unknown) | null;
  onerror: ((e: SpeechSynthesisErrorEvent) => unknown) | null;
}

export const voice = (lang: string, localService = true): SpeechSynthesisVoice => ({
  lang,
  localService,
  name: `${lang} ${localService ? "local" : "online"}`,
  voiceURI: lang,
  default: false,
});

export class FakeSynth extends EventTarget {
  spoken: FakeUtterance[] = [];
  speaking = false;
  pending = false;
  constructor(
    public voices: SpeechSynthesisVoice[] = [],
    readonly log: string[] = [],
  ) {
    super();
  }
  getVoices() {
    return this.voices;
  }
  speak(u: FakeUtterance) {
    this.log.push("speak");
    this.spoken.push(u);
    this.speaking = true;
  }
  cancel() {
    this.log.push("cancel");
    this.speaking = false;
  }
  finish(u = this.spoken.at(-1)!) {
    this.speaking = false;
    u.onend?.({} as SpeechSynthesisEvent);
  }
  addVoices(...v: SpeechSynthesisVoice[]) {
    this.voices = [...this.voices, ...v];
    this.dispatchEvent(new Event("voiceschanged"));
  }
}

export const makeUtterance = (text: string): FakeUtterance => ({ text, lang: "", voice: null, onend: null, onerror: null });

export const message = (id: number, text: string, language: Language | null = "en", role: Message["role"] = "agent"): Message => ({
  id,
  role,
  text,
  language,
  created_at: "2026-12-23T05:00:00Z",
  author: null,
  delivered: true,
});
