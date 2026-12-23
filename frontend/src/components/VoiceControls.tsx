import type { MicState } from "@/lib/voice/input";
import type { Language } from "@/lib/types";
import { langTag } from "@/lib/format";
import { Icon } from "./Icon";

const MIC_LABEL: Record<Language, { start: string; stop: string }> = {
  en: { start: "Speak your message", stop: "Stop listening" },
  hi: { start: "बोलकर लिखें", stop: "सुनना बंद करें" },
  hinglish: { start: "Bolkar likhiye", stop: "Sunna band karein" },
  ta: { start: "பேசி எழுதுங்கள்", stop: "கேட்பதை நிறுத்துங்கள்" },
};

/** Fills the message box by voice. Off while a reply is spoken, so it is not heard as the customer. */
export function MicButton({
  language,
  state,
  speaking,
  canSend,
  onClick,
}: {
  language: Language;
  state: MicState;
  speaking: boolean;
  canSend: boolean;
  onClick: () => void;
}) {
  const on = state === "starting" || state === "listening";
  const label = MIC_LABEL[language][on ? "stop" : "start"];
  return (
    <button
      type="button"
      className={`phone__mic ${on ? "is-on" : ""}`}
      aria-label={label}
      title={label}
      lang={langTag(language)}
      disabled={state === "stopping" || (!on && (speaking || !canSend))}
      onClick={onClick}
    >
      <Icon name={on ? "stop" : "mic"} />
    </button>
  );
}

/** The row under the message box: PII hint, spoken-replies switch, and what went wrong. */
export function VoiceRow({
  canListen,
  canSpeak,
  voiceOn,
  speaking,
  onVoice,
  onStop,
  notes,
}: {
  canListen: boolean;
  canSpeak: boolean;
  voiceOn: boolean;
  speaking: boolean;
  onVoice: (on: boolean) => void;
  onStop: () => void;
  notes: string[];
}) {
  return (
    <div className="phone__voice" lang="en">
      <p className="phone__hint">
        {canListen
          ? "Type addresses and phone numbers. Speech goes to your browser’s speech service."
          : "Voice input needs Chrome or Edge. You can type instead."}
      </p>
      {canSpeak ? (
        <div className="phone__speak">
          <label>
            <input type="checkbox" role="switch" checked={voiceOn} onChange={(e) => onVoice(e.target.checked)} /> Speak new replies
          </label>
          {speaking ? (
            <button type="button" className="phone__stop" onClick={onStop}>
              <Icon name="stop" size={12} /> Stop speaking
            </button>
          ) : null}
        </div>
      ) : null}
      <div role="status">
        {notes.map((n) => (
          <p key={n} className="phone__voicenote">
            {n}
          </p>
        ))}
      </div>
    </div>
  );
}
