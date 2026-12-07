// Test driver: reads a scenario input on stdin, calls runHooks, prints the verdict.
// Input: {"event", "tool", "arguments", "hooks", "result"?, "result_size"?, "max_bytes"?, "cwd"?}.
// `arguments` is the JSON string a model would send; an object is written out as compact JSON.
// "result_size": n makes the tool's result n letters x, to test input larger than a pipe holds.

import { readFileSync } from "node:fs";
import { isDeepStrictEqual } from "node:util";
import { runHooks } from "../hooks.ts";

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  const before = structuredClone(args);
  const toolArgs = typeof args.arguments === "string" ? args.arguments : JSON.stringify(args.arguments);
  const result = "result_size" in args ? "x".repeat(args.result_size) : args.result;
  const verdict = await runHooks(args.event, args.tool, toolArgs, args.hooks,
    { cwd: args.cwd ?? ".", result, maxBytes: args.max_bytes ?? 10000 });
  const changed = !isDeepStrictEqual(args, before);
  console.log(JSON.stringify(changed ? { error: "driver: the function changed its input" } : { result: verdict }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
