import type { NextConfig } from "next";
import { PHASE_DEVELOPMENT_SERVER } from "next/constants";

// Static export only (HANDOFF §7 / agreed frontend architecture): no API routes, no server
// actions, no SSR, no middleware. `trailingSlash` emits `console/index.html` style files so
// any static server (FastAPI StaticFiles with html=True, or a CDN) serves `/console/` and
// `/console/?c=<id>` without rewrite rules.
const base: NextConfig = {
  output: "export",
  trailingSlash: true,
  images: { unoptimized: true },
  reactStrictMode: true,
  poweredByHeader: false,
};

/**
 * `next dev` only: proxy `/api/*` to a local backend so the console runs same-origin, as it
 * does when FastAPI serves the export. Never part of a build: rewrites do not exist in a static
 * export, and `next build` runs in another phase. Backend address: CONSOLE_DEV_BACKEND,
 * default http://127.0.0.1:8000.
 */
export default function config(phase: string): NextConfig {
  if (phase !== PHASE_DEVELOPMENT_SERVER) return base;
  const backend = (process.env.CONSOLE_DEV_BACKEND ?? "http://127.0.0.1:8000").replace(/\/$/, "");
  const { output: _export, ...dev } = base;
  return {
    ...dev,
    // Keep /api/... paths as they are (no trailing-slash redirect before the proxy).
    skipTrailingSlashRedirect: true,
    // No gzip in the dev server: it buffers the proxied SSE stream (C7.1) until the buffer fills.
    compress: false,
    // Do not let `next dev` write AGENTS.md / upgrade notes into the repo.
    agentRules: false,
    experimental: { agentUpgrade: false },
    async rewrites() {
      return [{ source: "/api/:path*", destination: `${backend}/api/:path*` }];
    },
  };
}
