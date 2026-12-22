import type { NextConfig } from "next";

// Static export only (HANDOFF §7 / agreed frontend architecture): no API routes, no server
// actions, no SSR, no middleware. `trailingSlash` emits `console/index.html` style files so
// any static server (FastAPI StaticFiles with html=True, or a CDN) serves `/console/` and
// `/console/?c=<id>` without rewrite rules.
const nextConfig: NextConfig = {
  output: "export",
  trailingSlash: true,
  images: { unoptimized: true },
  reactStrictMode: true,
  poweredByHeader: false,
};

export default nextConfig;
