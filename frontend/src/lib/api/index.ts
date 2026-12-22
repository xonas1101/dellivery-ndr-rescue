import type { ConsoleApi } from "./client";
import { MockConsoleApi } from "./mock";

export type { ConsoleApi } from "./client";
export { ApiError } from "./client";

let instance: ConsoleApi | null = null;

/**
 * The console's API client. F-01: always the mock (the console API, C6, is not published).
 * F-02 switches on NEXT_PUBLIC_API_MODE ("mock" | "http") and returns the HTTP client.
 */
export function getApi(): ConsoleApi {
  instance ??= new MockConsoleApi({ latencyMs: 150 });
  return instance;
}
