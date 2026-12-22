"use client";

import { useEffect, useState } from "react";

type Theme = "system" | "light" | "dark";
const KEY = "ndr-theme";

/** Three-way segmented control. "System" follows the OS (prefers-color-scheme). */
export function ThemeToggle() {
  const [theme, setTheme] = useState<Theme>("system");

  useEffect(() => {
    try {
      const t = localStorage.getItem(KEY);
      if (t === "light" || t === "dark") setTheme(t);
    } catch {
      /* storage blocked: stay on system */
    }
  }, []);

  function choose(t: Theme) {
    setTheme(t);
    const root = document.documentElement;
    try {
      if (t === "system") {
        delete root.dataset.theme;
        localStorage.removeItem(KEY);
      } else {
        root.dataset.theme = t;
        localStorage.setItem(KEY, t);
      }
    } catch {
      if (t === "system") delete root.dataset.theme;
      else root.dataset.theme = t;
    }
  }

  return (
    <fieldset className="segmented" aria-label="Colour theme">
      <legend className="sr-only">Colour theme</legend>
      {(["system", "light", "dark"] as const).map((t) => (
        <label key={t} className={`segmented__item ${theme === t ? "is-on" : ""}`}>
          <input type="radio" name="theme" value={t} checked={theme === t} onChange={() => choose(t)} className="sr-only" />
          {t === "system" ? "Auto" : t === "light" ? "Light" : "Dark"}
        </label>
      ))}
    </fieldset>
  );
}
