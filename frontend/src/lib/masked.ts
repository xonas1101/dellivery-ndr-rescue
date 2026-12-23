/**
 * The server masks PII in every text it returns (C6.1, `mask_pii`), leaving tokens such as
 * `[ADDR_1]`, `[HOUSE_1]`, `[PIN_1]`, `[PHONE_1]`, `[NAME_1]`, `[NUM_1]`. The console shows
 * the text exactly as received and renders each token as a labelled "hidden" chip.
 * The names are those of backend/app/safety/pii.py; its log masking leaves the number out.
 */

export type MaskedSegment = { kind: "text"; text: string } | { kind: "token"; token: string; label: string };

const TOKEN = /\[(?:([A-Z]+)_\d+|(PHONE|NAME|ADDR|LANDMARK|PIN|HOUSE|EMAIL|NUM))\]/g;

const LABEL: Record<string, string> = {
  ADDR: "address hidden",
  HOUSE: "house no. hidden",
  PIN: "pincode hidden",
  PHONE: "phone hidden",
  NAME: "name hidden",
  NUM: "number hidden",
  EMAIL: "email hidden",
  LANDMARK: "landmark hidden",
};

export function maskLabel(kind: string): string {
  return LABEL[kind] ?? `${kind.toLowerCase()} hidden`;
}

export function splitMasked(text: string): MaskedSegment[] {
  const out: MaskedSegment[] = [];
  let last = 0;
  for (const m of text.matchAll(TOKEN)) {
    const i = m.index ?? 0;
    if (i > last) out.push({ kind: "text", text: text.slice(last, i) });
    out.push({ kind: "token", token: m[0], label: maskLabel((m[1] ?? m[2])!) });
    last = i + m[0].length;
  }
  if (last < text.length) out.push({ kind: "text", text: text.slice(last) });
  return out;
}

export function hasMasked(text: string): boolean {
  return splitMasked(text).some((p) => p.kind === "token");
}
