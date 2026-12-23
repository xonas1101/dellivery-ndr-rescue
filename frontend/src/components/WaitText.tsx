import type { WaitNote } from "@/lib/demoChat";

/** A note with an optional countdown. Only the text is a live region: the tick would be read out every second. */
export function WaitText({ note }: { note: WaitNote }) {
  return (
    <>
      <span role="status">{note.text}</span>
      {note.tick ? <> <span>{note.tick}</span></> : null}
    </>
  );
}
