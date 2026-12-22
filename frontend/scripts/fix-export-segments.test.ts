import { mkdirSync, mkdtempSync, readFileSync, writeFileSync, existsSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
// @ts-expect-error plain ESM script without types
import { fixSegments } from "./fix-export-segments.mjs";

describe("fixSegments", () => {
  it("copies nested segment files to the flat names the client requests", () => {
    const out = mkdtempSync(join(tmpdir(), "ndr-out-"));
    mkdirSync(join(out, "console", "__next.console"), { recursive: true });
    writeFileSync(join(out, "console", "__next.console", "__PAGE__.txt"), "page");
    writeFileSync(join(out, "console", "__next._tree.txt"), "tree");
    mkdirSync(join(out, "_next", "static"), { recursive: true });

    const copies = fixSegments(out);
    expect(copies).toHaveLength(1);
    expect(readFileSync(join(out, "console", "__next.console.__PAGE__.txt"), "utf8")).toBe("page");
    // Second run is a no-op; existing files are never overwritten.
    writeFileSync(join(out, "console", "__next.console.__PAGE__.txt"), "kept");
    expect(fixSegments(out)).toHaveLength(0);
    expect(readFileSync(join(out, "console", "__next.console.__PAGE__.txt"), "utf8")).toBe("kept");
    expect(existsSync(join(out, "console", "__next._tree.txt"))).toBe(true);
  });
});
