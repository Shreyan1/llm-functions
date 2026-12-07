// Test driver: reads a scenario input on stdin, runs each check, prints the verdicts.
// `arguments` is the JSON string a model would send; an object is written out as compact JSON.

import { readFileSync } from "node:fs";
import { checkPermission } from "../permission_rules.ts";

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  const before = structuredClone(args);
  const verdicts = [];
  for (const check of args.checks) {
    const text = typeof check.arguments === "string" ? check.arguments : JSON.stringify(check.arguments);
    verdicts.push(checkPermission(check.tool, text, args.rules, {
      default: args.default ?? "ask",
      fields: args.fields ?? undefined,
      root: args.root ?? "",
    }));
  }
  const same = JSON.stringify(args) === JSON.stringify(before);
  console.log(JSON.stringify(same ? { result: verdicts } : { error: "driver: the function changed its input" }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
