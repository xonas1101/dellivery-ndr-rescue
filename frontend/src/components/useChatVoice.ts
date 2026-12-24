"use client";

import { useEffect, useRef, useState } from "react";
import type { Language, Message } from "@/lib/types";
import { createVoiceInput, recogniserClass, type MicState, type VoiceInput } from "@/lib/voice/input";
import { createSpeaker, messagesToSpeak, speechLang, turnLanguage, type Speaker } from "@/lib/voice/output";

/** True when this browser has speech output at all (whether it has a voice is known later). */
export function speechOutputExists(): boolean {
  return typeof window !== "undefined" && "speechSynthesis" in window && "SpeechSynthesisUtterance" in window;
}

/**
 * Connects the browser's speech objects to one conversation's chat. The rules live in
 * `lib/voice`; this only holds state for rendering. It is given no way to send.
 */
export function useChatVoice(o: {
  messages: Message[];
  language: Language;
  voiceOn: boolean;
  /** The chat was just created on this page, so its opening message is new. */
  fresh: boolean;
  setDraft: (update: (draft: string) => string) => void;
}) {
  const { messages, language, voiceOn, fresh, setDraft } = o;
  const [Recogniser] = useState(() => recogniserClass(typeof window === "undefined" ? undefined : window));
  const [canSpeak] = useState(speechOutputExists);
  const [mic, setMic] = useState<MicState>("off");
  const [interim, setInterim] = useState("");
  const [speaking, setSpeaking] = useState(false);
  const [micNote, setMicNote] = useState<string | null>(null);
  const [speakNote, setSpeakNote] = useState<string | null>(null);
  const input = useRef<VoiceInput | null>(null);
  const speaker = useRef<Speaker | null>(null);

  useEffect(() => {
    const sp = canSpeak
      ? createSpeaker({
          synth: window.speechSynthesis,
          makeUtterance: (text) => new SpeechSynthesisUtterance(text),
          onSpeaking: setSpeaking,
          onNote: setSpeakNote,
        })
      : null;
    const inp = Recogniser
      ? createVoiceInput({
          recogniser: new Recogniser(),
          setDraft,
          synth: canSpeak ? window.speechSynthesis : null,
          isSpeaking: () => sp?.isSpeaking() ?? false,
          onState: (s) => {
            setMic(s);
            sp?.hold(s !== "off");
          },
          onInterim: setInterim,
          onNote: setMicNote,
        })
      : null;
    speaker.current = sp;
    input.current = inp;
    return () => {
      inp?.dispose();
      sp?.dispose();
    };
  }, [Recogniser, canSpeak, setDraft]);

  const next = turnLanguage(messages, language);

  // Turning voice on checks for a voice at once; turning it off silences what is being said.
  useEffect(() => {
    if (voiceOn) speaker.current?.check(next);
    else {
      speaker.current?.stop();
      setSpeakNote(null);
    }
  }, [voiceOn, next]);

  const shown = useRef<Message[]>([]);
  useEffect(() => {
    const say = messagesToSpeak(shown.current, messages, voiceOn, fresh);
    shown.current = messages;
    if (say.length) speaker.current?.speak(say, language);
  }, [messages, voiceOn, fresh, language]);

  return {
    canListen: Recogniser != null,
    canSpeak,
    mic,
    interim,
    speaking,
    notes: [micNote, voiceOn ? speakNote : null].filter((n): n is string => n != null),
    toggleMic: () => {
      if (mic === "off") input.current?.start(speechLang(next));
      else input.current?.stop();
    },
    /** Before a message is sent: nothing heard after this may land in the next draft. */
    endListening: () => {
      input.current?.cancel();
      setMicNote(null);
    },
    stopSpeaking: () => speaker.current?.stop(),
  };
}
