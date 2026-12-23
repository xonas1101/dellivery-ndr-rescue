// The part of the Web Speech recognition API this app uses. TypeScript's DOM library has the
// result types but not the recogniser itself, which Chrome and Edge expose with a prefix.

export interface SpeechResultEvent {
  readonly resultIndex: number;
  readonly results: ArrayLike<ArrayLike<{ readonly transcript: string }> & { readonly isFinal: boolean }>;
}

export interface SpeechRecogniser {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  onstart: (() => void) | null;
  onresult: ((e: SpeechResultEvent) => void) | null;
  onerror: ((e: { readonly error: string }) => void) | null;
  onend: (() => void) | null;
  start(): void;
  stop(): void;
  abort(): void;
}

export type SpeechRecogniserClass = new () => SpeechRecogniser;
