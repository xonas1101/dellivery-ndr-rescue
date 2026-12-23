import type { Metadata, Viewport } from "next";
import "./tokens.css";
import "./base.css";
import "./components.css";
import "./home.css";
import { notoDevanagari, notoLatin, notoTamil } from "./fonts";

export const metadata: Metadata = {
  title: { default: "Dellivery NDR desk", template: "%s | Dellivery NDR desk" },
  description: "Dellivery NDR rescue: ops console and customer chat.",
  robots: { index: false, follow: false },
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#f6f7f4" },
    { media: "(prefers-color-scheme: dark)", color: "#151b1f" },
  ],
};

// Runs before paint so a stored theme never flashes. Static: no user data involved.
const THEME_SCRIPT = `try{var t=localStorage.getItem("ndr-theme");if(t==="light"||t==="dark")document.documentElement.dataset.theme=t}catch(e){}`;

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html
      lang="en"
      className={`${notoLatin.variable} ${notoDevanagari.variable} ${notoTamil.variable}`}
      suppressHydrationWarning
    >
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
      </head>
      <body>{children}</body>
    </html>
  );
}
