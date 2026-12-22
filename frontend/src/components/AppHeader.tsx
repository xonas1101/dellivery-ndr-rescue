import Link from "next/link";
import type { ReactNode } from "react";
import { ThemeToggle } from "./ThemeToggle";

export function AppHeader({ current, children }: { current: "console" | "metrics" | "chat" | "design" | "home"; children?: ReactNode }) {
  const nav = [
    { href: "/console/", key: "console", label: "Queue" },
    { href: "/metrics/", key: "metrics", label: "Metrics" },
    { href: "/chat/", key: "chat", label: "Customer chat" },
    { href: "/design/", key: "design", label: "Design system" },
  ] as const;
  return (
    <header className="appbar">
      <Link href="/" className="appbar__brand">
        <span className="appbar__mark" aria-hidden="true" />
        <span className="appbar__name">Dellivery</span>
        <span className="appbar__product">NDR desk</span>
      </Link>
      <nav aria-label="Main" className="appbar__nav">
        {nav.map((n) => (
          <Link key={n.key} href={n.href} className="appbar__link" aria-current={current === n.key ? "page" : undefined}>
            {n.label}
          </Link>
        ))}
      </nav>
      <div className="appbar__status">{children}</div>
      <ThemeToggle />
    </header>
  );
}
