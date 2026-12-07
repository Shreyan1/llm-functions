// Test driver: reads a scenario input on stdin, calls init, prints the result.
// Input: {root, names?, max_chars?, max_entries?, max_bytes?, focus?}.
// "write_bytes" writes raw bytes first, for files that are not valid UTF-8.

import { readFileSync, writeFileSync } from "node:fs";
import { init } from "../init.ts";
import { fromEnv } from "../../../00-start-here/client/llm.ts";

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  for (const [name, values] of Object.entries(args.write_bytes ?? {})) {
    writeFileSync(name, Buffer.from(values as number[]));
  }
  const before = structuredClone(args);
  const result = await init(args.root, fromEnv(), {
    names: args.names ?? ["AGENTS.md"],
    maxChars: args.max_chars ?? 2000,
    maxEntries: args.max_entries ?? 50,
    maxBytes: args.max_bytes ?? 16384,
    focus: args.focus ?? "",
  });
  const same = JSON.stringify(args) === JSON.stringify(before);
  console.log(JSON.stringify(same ? { result } : { error: "driver: the function changed its input" }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
