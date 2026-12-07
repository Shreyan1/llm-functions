// Test driver: reads a scenario input on stdin, calls buildSystemPrompt, prints the result.
// The function never calls a model, so no client is built.

import { readFileSync } from "node:fs";
import { buildSystemPrompt } from "../system_prompt.ts";

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  const before = structuredClone(args);
  const result = buildSystemPrompt(
    args.role, args.env ?? null, args.tools ?? null, args.instructions ?? null, args.budget,
  );
  const same = JSON.stringify(args) === JSON.stringify(before);
  console.log(JSON.stringify(same ? { result } : { error: "driver: the function changed its input" }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
