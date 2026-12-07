// Test driver: reads a scenario input on stdin, calls compact, prints the result.

import { readFileSync } from "node:fs";
import { compact } from "../compact.ts";
import { fromEnv } from "../../../00-start-here/client/llm.ts";

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  const before = structuredClone(args);
  const messages = await compact(args.messages, fromEnv(), {
    focus: args.focus ?? "",
    keepLast: args.keep_last ?? 0,
    maxToolChars: args.max_tool_chars ?? 2000,
  });
  const same = JSON.stringify(args) === JSON.stringify(before);
  console.log(JSON.stringify(same ? { result: { messages } } : { error: "driver: the function changed its input" }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
