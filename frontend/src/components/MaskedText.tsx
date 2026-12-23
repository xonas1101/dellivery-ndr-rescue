import { splitMasked } from "@/lib/masked";

/**
 * Text exactly as the server returned it (C6.1), with each mask token shown as a quiet chip.
 * The token itself stays in the accessible name so nothing is invented or hidden twice.
 */
export function MaskedText({ text }: { text: string }) {
  const parts = splitMasked(text);
  if (parts.length === 1 && parts[0]!.kind === "text") return <>{text}</>;
  return (
    <>
      {parts.map((p, i) =>
        p.kind === "text" ? (
          <span key={i}>{p.text}</span>
        ) : (
          <span key={i} className="masked" lang="en" title={`${p.label} by the server (${p.token})`}>
            <span aria-hidden="true">{p.label}</span>
            <span className="sr-only">{`${p.label} (${p.token})`}</span>
          </span>
        ),
      )}
    </>
  );
}
