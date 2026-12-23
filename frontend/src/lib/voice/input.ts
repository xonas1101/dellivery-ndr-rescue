import type { SpeechRecogniser, SpeechRecogniserClass } from "./speech";

/** `starting`: asked, the browser has not opened the microphone yet (permission prompt). */
export type MicState = "off" | "starting" | "listening" | "stopping";

export const INPUT_NOTES = {
  added: "Added to the message box. Check it, then tap Send.",
  speaking: "Wait until the reply has been spoken, or stop it first.",
  "not-allowed": "The microphone is blocked for this page. Allow it in the browser’s site settings, or type your message.",
  "audio-capture": "No microphone was found. Type your message instead.",
  "no-speech": "No speech was recognised. Try again, or type your message.",
  network: "The browser’s speech service did not answer. Type your message instead.",
  "language-not-supported": "This browser cannot recognise speech in this language. Type your message instead.",
  other: "Voice input stopped with an error. Try again, or type your message.",
} as const;

const ERROR_NOTE: Record<string, string> = {
  "not-allowed": INPUT_NOTES["not-allowed"],
  "service-not-allowed": INPUT_NOTES["not-allowed"],
  "audio-capture": INPUT_NOTES["audio-capture"],
  "no-speech": INPUT_NOTES["no-speech"],
  network: INPUT_NOTES.network,
  "language-not-supported": INPUT_NOTES["language-not-supported"],
};

/** The browser's recogniser, under its standard or prefixed name; null when it has none. */
export function recogniserClass(host: unknown): SpeechRecogniserClass | null {
  const h = (host ?? {}) as { SpeechRecognition?: SpeechRecogniserClass; webkitSpeechRecognition?: SpeechRecogniserClass };
  return h.SpeechRecognition ?? h.webkitSpeechRecognition ?? null;
}

/** An empty draft is replaced; a typed one gets the transcript after one space. */
export function joinDraft(draft: string, transcript: string): string {
  const said = transcript.trim();
  if (!said) return draft;
  const typed = draft.trimEnd();
  return typed ? `${typed} ${said}` : said;
}

export interface VoiceInput {
  /** False when it did not start (a reply is being spoken, or it is already on). */
  start(lang: string): boolean;
  /** Ends listening; what was said so far still arrives. */
  stop(): void;
  /** Ends listening and drops whatever would still arrive. */
  cancel(): void;
  dispose(): void;
}

/**
 * Speech to draft. It has no way to send: a final transcript goes to `setDraft` and the person
 * taps Send. While a confirm-back is open, a misheard "yes" would otherwise book a delivery.
 * Transcripts are not logged or kept here.
 */
export function createVoiceInput(o: {
  recogniser: SpeechRecogniser;
  setDraft: (update: (draft: string) => string) => void;
  synth: Pick<SpeechSynthesis, "cancel" | "speaking" | "pending"> | null;
  /** The speaker's own view; it also covers an utterance the browser has not begun. */
  isSpeaking?: () => boolean;
  onState?: (s: MicState) => void;
  onInterim?: (text: string) => void;
  onNote?: (note: string | null) => void;
}): VoiceInput {
  const rec = o.recogniser;
  let state: MicState = "off";
  /** Results are taken only while true: one final result per session, none after cancel. */
  let open = false;
  let reported = false;
  let disposed = false;

  const setState = (s: MicState) => {
    if (s === state) return;
    state = s;
    if (!disposed) o.onState?.(s);
  };
  const note = (n: string | null) => {
    if (!disposed) o.onNote?.(n);
  };
  const interim = (t: string) => {
    if (!disposed) o.onInterim?.(t);
  };

  rec.continuous = false;
  rec.interimResults = true;
  rec.onstart = () => {
    if (state === "starting") setState("listening");
  };
  rec.onresult = (e) => {
    if (!open) return;
    let final = "";
    let partial = "";
    for (let i = e.resultIndex; i < e.results.length; i++) {
      const r = e.results[i]!;
      const said = r[0]?.transcript ?? "";
      if (r.isFinal) final += said;
      else partial += said;
    }
    if (!final.trim()) return interim(partial);
    open = false;
    reported = true;
    interim("");
    o.setDraft((d) => joinDraft(d, final));
    note(INPUT_NOTES.added);
  };
  rec.onerror = (e) => {
    if (!open) return;
    open = false;
    reported = true;
    note(ERROR_NOTE[e.error] ?? INPUT_NOTES.other);
  };
  rec.onend = () => {
    if (open && !reported) note(INPUT_NOTES["no-speech"]);
    open = false;
    interim("");
    setState("off");
  };

  const cancel = () => {
    if (state === "off") return;
    open = false;
    interim("");
    setState("stopping");
    rec.abort();
  };

  return {
    start(lang) {
      if (disposed || state !== "off") return false;
      if (o.isSpeaking?.() || o.synth?.speaking || o.synth?.pending) {
        note(INPUT_NOTES.speaking);
        return false;
      }
      o.synth?.cancel();
      rec.lang = lang;
      open = true;
      reported = false;
      note(null);
      setState("starting");
      try {
        rec.start();
        return true;
      } catch {
        open = false;
        setState("off");
        note(INPUT_NOTES.other);
        return false;
      }
    },
    stop() {
      if (state !== "starting" && state !== "listening") return;
      setState("stopping");
      rec.stop();
    },
    cancel,
    dispose() {
      disposed = true;
      cancel();
    },
  };
}
