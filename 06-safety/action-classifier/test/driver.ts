// Test driver: reads a scenario input on stdin, calls classifyAction, prints the verdict.
// `arguments` is the JSON string a model would send; an object is written out as compact JSON.

import { readFileSync } from "node:fs";
import { classifyAction } from "../action_classifier.ts";
import { fromEnv } from "../../../00-start-here/client/llm.ts";

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  const before = structuredClone(args);
  const raw = args.arguments ?? "";
  const text = raw !== null && typeof raw === "object" && !Array.isArray(raw) ? JSON.stringify(raw) : raw;
  const verdict = await classifyAction(args.messages, args.tool, text, fromEnv());
  const same = JSON.stringify(args) === JSON.stringify(before);
  console.log(JSON.stringify(same ? { result: verdict } : { error: "driver: the function changed its input" }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
