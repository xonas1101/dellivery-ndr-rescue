import type { ConsoleApi } from "./client";
import { HttpDemoApi, type DemoApi } from "./demo";
import { MockDemoApi } from "./demoMock";
import { HttpConsoleApi } from "./http";
import { MockConsoleApi } from "./mock";

export type { ConsoleApi } from "./client";
export type { DemoApi } from "./demo";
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

let demoInstance: DemoApi | null = null;

/**
 * The C8 client paired with `getApi()`: in mock mode it simulates C8 on the same mock data, so
 * a demo NDR made in the chat also appears in the mock queue and trace.
 */
export function getDemoApi(): DemoApi {
  if (demoInstance) return demoInstance;
  const api = getApi();
  demoInstance = api instanceof MockConsoleApi ? new MockDemoApi(api, { latencyMs: 150 }) : new HttpDemoApi();
  return demoInstance;
}

/** Customer chat link for a demo conversation; keeps `mock=1`. The id is a uuid, never PII. */
export function chatHref(id: string | null, mode: ApiMode): string {
  const p = new URLSearchParams();
  if (id) p.set("c", id);
  if (mode === "mock") p.set("mock", "1");
  const s = p.toString();
  return `/chat/${s ? `?${s}` : ""}`;
}

/** Console link for a conversation; keeps `mock=1` so sample-data browsing stays on sample data. */
export function consoleHref(id: string | null, mode: ApiMode): string {
  const p = new URLSearchParams();
  if (id) p.set("c", id);
  if (mode === "mock") p.set("mock", "1");
  const s = p.toString();
  return `/console/${s ? `?${s}` : ""}`;
}
