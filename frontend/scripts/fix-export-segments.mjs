// Post-build fix for Next 16 static export segment files.
//
// The client router requests prefetch segments at a flat, dot-joined name
// (`console/__next.console.__PAGE__.txt`, from convertSegmentPathToStaticExportFilename),
// but `next build` on this machine writes them nested (`console/__next.console/__PAGE__.txt`).
// The mismatch shows up as 404s in the browser console on every prefetch. This copies each
// nested segment file to the flat name the client asks for. It never overwrites an existing
// file, so it is a no-op wherever Next already writes the flat names.

import { copyFileSync, existsSync, readdirSync, statSync } from "node:fs";
import { join, relative, sep } from "node:path";
import { fileURLToPath } from "node:url";

/** Returns the list of [from, to] copies made under `outDir`. */
export function fixSegments(outDir) {
  const copies = [];
  const walk = (dir) => {
    for (const name of readdirSync(dir)) {
      const full = join(dir, name);
      if (!statSync(full).isDirectory()) continue;
      if (name.startsWith("__next.")) {
        for (const file of listFiles(full)) {
          const rest = relative(full, file).split(sep).join(".");
          const target = join(dir, `${name}.${rest}`);
          if (!existsSync(target)) {
            copyFileSync(file, target);
            copies.push([file, target]);
          }
        }
      } else if (name !== "_next") {
        walk(full);
      }
    }
  };
  walk(outDir);
  return copies;
}

function listFiles(dir) {
  const out = [];
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) out.push(...listFiles(full));
    else if (name.endsWith(".txt")) out.push(full);
  }
  return out;
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  const outDir = process.argv[2] ?? "out";
  const copies = fixSegments(outDir);
  console.log(`fix-export-segments: ${copies.length} segment file(s) flattened in ${outDir}`);
}
