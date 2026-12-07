// Test driver: reads a scenario input on stdin, calls instructionFiles, prints the result.
// Input: {cwd, root, names?, user_files?, allow?, max_bytes?, max_depth?}. No model is used.
// "write_bytes" writes raw bytes first, for files that are not valid UTF-8.

import { readFileSync, writeFileSync } from "node:fs";
import { instructionFiles } from "../instruction_files.ts";

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  for (const [name, values] of Object.entries(args.write_bytes ?? {})) {
    writeFileSync(name, Buffer.from(values as number[]));
  }
  const before = structuredClone(args);
  const result = instructionFiles(args.cwd, args.root, {
    names: args.names ?? ["AGENTS.md"],
    userFiles: args.user_files ?? [],
    allow: args.allow ?? [],
    maxBytes: args.max_bytes ?? 16384,
    maxDepth: args.max_depth ?? 4,
  });
  const same = JSON.stringify(args) === JSON.stringify(before);
  console.log(JSON.stringify(same ? { result } : { error: "driver: the function changed its input" }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
