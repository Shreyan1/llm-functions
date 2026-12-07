// Test driver: reads a scenario input on stdin, calls autoCompact with the real compact, prints the result.

import { readFileSync } from "node:fs";
import { autoCompact } from "../auto_compact.ts";
import { compact } from "../../compact/compact.ts";
import { fromEnv } from "../../../00-start-here/client/llm.ts";

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  const before = structuredClone(args);
  const llm = fromEnv();
  const result = await autoCompact(
    args.messages,
    (messages, keepLast) => compact(messages, llm, { keepLast }),
    args.context_window,
    {
      reserveOutput: args.reserve_output ?? 2048,
      triggerTokens: args.trigger_tokens ?? null,
      usage: args.usage ?? null,
      usageMessages: args.usage_messages ?? 0,
    },
  );
  const same = JSON.stringify(args) === JSON.stringify(before);
  console.log(JSON.stringify(same ? { result } : { error: "driver: the function changed its input" }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
