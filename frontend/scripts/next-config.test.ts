import { PHASE_DEVELOPMENT_SERVER, PHASE_PRODUCTION_BUILD } from "next/constants";
import { describe, expect, it } from "vitest";
import config from "../next.config";

describe("next.config: the API proxy exists only in next dev", () => {
  it("build is a pure static export with no rewrites", () => {
    const c = config(PHASE_PRODUCTION_BUILD);
    expect(c.output).toBe("export");
    expect(c.rewrites).toBeUndefined();
  });
  it("dev proxies /api/* to the local backend, without gzip (it would buffer SSE)", async () => {
    const c = config(PHASE_DEVELOPMENT_SERVER);
    expect(c.output).toBeUndefined();
    expect(c.compress).toBe(false);
    const rules = (await c.rewrites!()) as { source: string; destination: string }[];
    expect(rules).toEqual([{ source: "/api/:path*", destination: "http://127.0.0.1:8000/api/:path*" }]);
  });
});
