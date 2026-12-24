import { readFileSync } from "node:fs";
import { createElement } from "react";
import { renderToString } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { OUTPUT_NOTES, createSpeaker } from "@/lib/voice/output";
import { FakeSynth, makeUtterance, message, voice } from "@/lib/voice/testFakes";
import { CustomerPhone } from "./CustomerPhone";
import { MicButton, VoiceRow } from "./VoiceControls";

const row = (over: Partial<Parameters<typeof VoiceRow>[0]> = {}) =>
  renderToString(
    createElement(VoiceRow, { canListen: true, canSpeak: true, voiceOn: false, speaking: false, onVoice: () => undefined, onStop: () => undefined, notes: [], ...over }),
  );
const mic = (over: Partial<Parameters<typeof MicButton>[0]> = {}) =>
  renderToString(createElement(MicButton, { language: "en", state: "off", speaking: false, canSend: true, onClick: () => undefined, ...over }));

describe("voice markup", () => {
  it("shows the PII hint next to the microphone", () => {
    expect(row()).toContain("Type addresses and phone numbers");
  });
  it("disables the microphone while a reply is spoken", () => {
    const synth = new FakeSynth([voice("en-IN")]);
    const speaker = createSpeaker({ synth, makeUtterance, onSpeaking: () => undefined, onNote: () => undefined });
    expect(mic({ speaking: speaker.isSpeaking() })).not.toMatch(/disabled/);
    speaker.speak([message(1, "hello")], "en");
    expect(mic({ speaking: speaker.isSpeaking() })).toMatch(/<button[^>]* disabled/);
  });
  it("disables it while sending is off, but a running microphone can always be stopped", () => {
    expect(mic({ canSend: false })).toMatch(/ disabled/);
    expect(mic({ canSend: false, state: "listening" })).not.toMatch(/ disabled/);
  });
  it("offers Stop only while speaking", () => {
    expect(row({ voiceOn: true })).not.toContain("Stop speaking");
    expect(row({ voiceOn: true, speaking: true })).toContain("Stop speaking");
  });
  it("shows the no-voice note", () => {
    expect(row({ voiceOn: true, notes: [OUTPUT_NOTES.noVoice] })).toContain("on-device voice for this language");
  });
  it("without a recognition API: no microphone, a Chrome or Edge note, and the reply is still text", () => {
    // Node has no speech objects, like a browser without them.
    const html = renderToString(
      createElement(CustomerPhone, {
        language: "ta", messages: [message(1, "வணக்கம்", "ta")], pending: [], options: [], canSend: true, note: null, onSend: async () => true, voiceOn: false, onVoice: () => undefined,
      }),
    );
    expect(html).toContain("Chrome or Edge");
    expect(html).not.toContain("phone__mic");
    expect(html).not.toContain("Type addresses and phone numbers");
    expect(html).toContain("வணக்கம்");
    expect(html).toMatch(/type="submit"/);
  });
});

describe("spoken replies switch", () => {
  it("is not tied to an open conversation, so it can be switched on before the first one", () => {
    // It used to store the conversation id: with none open, a click changed nothing.
    const src = readFileSync(new URL("./DemoView.tsx", import.meta.url), "utf8");
    expect(src).toMatch(/voiceOn=\{voiceOn\}\s+onVoice=\{setVoiceOn\}/);
  });
});
