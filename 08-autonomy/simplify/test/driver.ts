// Test driver: reads a scenario input on stdin, calls simplify, prints the result.

import { readFileSync } from "node:fs";
import { simplify } from "../simplify.ts";
import { fromEnv } from "../../../00-start-here/client/llm.ts";

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  const before = structuredClone(args);
  const result = await simplify(args.diff, args.files ?? {}, fromEnv(), {
    maxEdits: args.max_edits ?? 5,
    maxChars: args.max_chars ?? 24000,
    maxReplyChars: args.max_reply_chars ?? 16000,
  });
  const same = JSON.stringify(args) === JSON.stringify(before);
  console.log(JSON.stringify(same ? { result } : { error: "driver: the function changed its input" }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
