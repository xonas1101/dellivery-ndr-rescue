import { Noto_Sans, Noto_Sans_Devanagari, Noto_Sans_Tamil } from "next/font/google";

// Self-hosted at build time by next/font (no runtime request to Google; files land in out/_next).
// One family for all four languages so Latin, Devanagari and Tamil share x-height, stroke and
// rhythm in mixed lines ("Dellivery-இலிருந்து", "Saanjh Living ऑर्डर"). The wdth axis gives the
// condensed cut used for AWBs and pane titles, so no second typeface is needed.

export const notoLatin = Noto_Sans({
  subsets: ["latin", "latin-ext"],
  axes: ["wdth"],
  display: "swap",
  variable: "--font-noto-latin",
});

export const notoDevanagari = Noto_Sans_Devanagari({
  subsets: ["devanagari"],
  axes: ["wdth"],
  display: "swap",
  preload: false,
  variable: "--font-noto-deva",
});

export const notoTamil = Noto_Sans_Tamil({
  subsets: ["tamil"],
  axes: ["wdth"],
  display: "swap",
  preload: false,
  variable: "--font-noto-tamil",
});
