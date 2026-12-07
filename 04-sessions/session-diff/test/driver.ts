// Test driver: writes any raw "bytes" files under $WORKDIR, calls sessionDiff, prints the result.
//
// "bytes": {"name": [0, 255, ...]} creates files that are not UTF-8, which scenario "files" cannot hold.

import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";
import { sessionDiff } from "../session_diff.ts";

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  const before = structuredClone(args);
  for (const [name, data] of Object.entries((args.bytes ?? {}) as Record<string, number[]>)) {
    mkdirSync(dirname(name), { recursive: true });
    writeFileSync(name, Buffer.from(data));
  }
  const result = sessionDiff(args.root, args.saved, args.max_bytes ?? 1_000_000, args.max_changes ?? 1_000);
  const same = JSON.stringify(args) === JSON.stringify(before);
  console.log(JSON.stringify(same ? { result } : { error: "driver: the function changed its input" }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
