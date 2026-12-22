import type { ConsoleApi } from "./client";
import { HttpConsoleApi } from "./http";
import { MockConsoleApi } from "./mock";

export type { ConsoleApi } from "./client";
export { ApiError } from "./client";

export type ApiMode = "http" | "mock";

/**
 * Which client to use:
 * - build flag `NEXT_PUBLIC_API_MODE=mock` forces sample data for the whole build;
 * - otherwise the real API, unless the page URL carries `?mock=1` (no PII: a fixed flag).
 */
export function resolveMode(buildFlag: string | undefined, search: string): ApiMode {
  if (buildFlag === "mock") return "mock";
  const p = new URLSearchParams(search);
  return p.get("mock") === "1" ? "mock" : "http";
}

let instance: ConsoleApi | null = null;

export function getApi(): ConsoleApi {
  if (instance) return instance;
  const search = typeof window === "undefined" ? "" : window.location.search;
  const mode = resolveMode(process.env.NEXT_PUBLIC_API_MODE, search);
  instance = mode === "mock" ? new MockConsoleApi({ latencyMs: 150 }) : new HttpConsoleApi();
  return instance;
}

/** Console link for a conversation; keeps `mock=1` so sample-data browsing stays on sample data. */
export function consoleHref(id: string | null, mode: ApiMode): string {
  const p = new URLSearchParams();
  if (id) p.set("c", id);
  if (mode === "mock") p.set("mock", "1");
  const s = p.toString();
  return `/console/${s ? `?${s}` : ""}`;
}
