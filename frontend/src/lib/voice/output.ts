import type { Language, Message } from "../types";
import { cleanForSpeech } from "./clean";

/** Browsers load their voice list late; this long without a match means there is none. */
export const VOICE_WAIT_MS = 2_000;

export const OUTPUT_NOTES = {
  noVoice: "Spoken replies need an on-device voice for this language. Replies stay as text.",
  failed: "The browser could not speak the reply. The text is in the chat.",
} as const;

const SPEECH_LANG: Record<Language, string> = { en: "en-IN", hinglish: "en-IN", hi: "hi-IN", ta: "ta-IN" };

/** The locale for recognition and speech. There is no Hinglish locale; Indian English is closest. */
export function speechLang(language: Language): string {
  return SPEECH_LANG[language];
}

/** Language of the customer's next turn: the latest agent message's, else the conversation's. */
export function turnLanguage(messages: readonly Message[], conversation: Language): Language {
  return messages.findLast((m) => m.role === "agent")?.language ?? conversation;
}

/**
 * Agent messages in `next` that were not in `prev`, each id once. An empty `prev` is the first
 * load, so everything in `next` is history and nothing is spoken, except the opening message of a
 * chat just created here (`fresh`), as long as the customer has not answered yet.
 */
export function messagesToSpeak(prev: readonly Message[], next: readonly Message[], voiceOn: boolean, fresh = false): Message[] {
  if (!voiceOn) return [];
  if (prev.length === 0 && (!fresh || next.some((m) => m.role === "customer"))) return [];
  const seen = new Set(prev.map((m) => m.id));
  return next.filter((m) => {
    if (seen.has(m.id)) return false;
    seen.add(m.id);
    return m.role === "agent";
  });
}

/**
 * An on-device voice (`localService`) for the language, or null. An online voice would send the
 * message text to its vendor, so it is never used. Any accent of the language will do, except for
 * Hinglish, which only an Indian English voice reads well enough.
 */
export function pickVoice(voices: readonly SpeechSynthesisVoice[], language: Language): SpeechSynthesisVoice | null {
  const want = speechLang(language).toLowerCase();
  const tag = (v: SpeechSynthesisVoice) => v.lang.replace("_", "-").toLowerCase();
  const local = voices.filter((v) => v.localService === true);
  const exact = local.find((v) => tag(v) === want);
  if (exact || language === "hinglish") return exact ?? null;
  return local.find((v) => tag(v).split("-")[0] === want.split("-")[0]) ?? null;
}

/** What the speaker needs of a `SpeechSynthesisUtterance`. */
type Utterance = Pick<SpeechSynthesisUtterance, "text" | "lang" | "voice"> & {
  onend: ((e: SpeechSynthesisEvent) => unknown) | null;
  onerror: ((e: SpeechSynthesisErrorEvent) => unknown) | null;
};

interface Synth<U> extends Pick<EventTarget, "addEventListener" | "removeEventListener"> {
  getVoices(): SpeechSynthesisVoice[];
  speak(u: U): void;
  cancel(): void;
}

export interface Speaker {
  /** Speaks each message once, by id, in its own language. */
  speak(messages: readonly Message[], conversation: Language): void;
  /** Shows the no-voice note now if the language has none, instead of at the first reply. */
  check(language: Language): void;
  /** While held (microphone on), new replies wait. */
  hold(on: boolean): void;
  /** Stops speaking and drops what is waiting. */
  stop(): void;
  isSpeaking(): boolean;
  dispose(): void;
}

export function createSpeaker<U extends Utterance>(o: {
  synth: Synth<U>;
  makeUtterance: (text: string) => U;
  onSpeaking: (speaking: boolean) => void;
  onNote: (note: string | null) => void;
}): Speaker {
  const { synth } = o;
  const spoken = new Set<number>();
  /** Handed to the browser and not finished. Also keeps them referenced, or Chrome may drop `onend`. */
  const active = new Set<U>();
  let queue: { text: string | null; language: Language }[] = [];
  let missing: Language | null = null;
  let held = false;
  let gaveUp = false;
  let timer: ReturnType<typeof setTimeout> | null = null;

  const done = (u: U) => {
    if (active.delete(u) && active.size === 0) o.onSpeaking(false);
  };

  const utter = (text: string, language: Language, voice: SpeechSynthesisVoice) => {
    const u = o.makeUtterance(text);
    u.lang = speechLang(language);
    u.voice = voice;
    u.onend = () => done(u);
    u.onerror = (e) => {
      if (!active.has(u)) return;
      done(u);
      if (e.error !== "canceled" && e.error !== "interrupted") o.onNote(OUTPUT_NOTES.failed);
    };
    active.add(u);
    if (active.size === 1) o.onSpeaking(true);
    synth.speak(u);
  };

  const drain = () => {
    while (!held && queue.length) {
      const { text, language } = queue[0]!;
      const voice = pickVoice(synth.getVoices(), language);
      if (!voice && !gaveUp) {
        timer ??= setTimeout(() => {
          gaveUp = true;
          drain();
        }, VOICE_WAIT_MS);
        return;
      }
      queue.shift();
      missing = voice ? null : language;
      o.onNote(voice ? null : OUTPUT_NOTES.noVoice);
      if (voice && text) utter(text, language, voice);
    }
  };

  const onVoices = () => {
    if (missing && pickVoice(synth.getVoices(), missing)) {
      missing = null;
      o.onNote(null);
    }
    drain();
  };
  synth.addEventListener("voiceschanged", onVoices);

  const stop = () => {
    queue = [];
    const was = active.size > 0;
    active.clear();
    synth.cancel();
    if (was) o.onSpeaking(false);
  };

  return {
    speak(messages, conversation) {
      for (const m of messages) {
        if (spoken.has(m.id)) continue;
        spoken.add(m.id);
        const language = m.language ?? conversation;
        const text = cleanForSpeech(m.text, language);
        if (text) queue.push({ text, language });
      }
      drain();
    },
    check(language) {
      queue.push({ text: null, language });
      drain();
    },
    hold(on) {
      held = on;
      drain();
    },
    stop,
    isSpeaking: () => active.size > 0,
    dispose() {
      synth.removeEventListener("voiceschanged", onVoices);
      if (timer) clearTimeout(timer);
      stop();
    },
  };
}
