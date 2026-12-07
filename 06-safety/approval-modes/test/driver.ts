// Test driver: reads a scenario input on stdin, runs each check, prints the outcomes.
// A check without a "verdict" gets one from checkPermission (06-safety/permission-rules) with input "rules".
// `arguments` is the JSON string a model would send; an object is written out as compact JSON.

import { readFileSync } from "node:fs";
import { applyMode } from "../approval_modes.ts";
import { checkPermission } from "../../permission-rules/permission_rules.ts";

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  const before = structuredClone(args);
  const root = args.root ?? "";
  const outcomes = [];
  for (const check of args.checks) {
    const text = typeof check.arguments === "string" ? check.arguments : JSON.stringify(check.arguments);
    const verdict = check.verdict ?? checkPermission(check.tool, text, args.rules ?? {}, { root });
    outcomes.push(applyMode(check.mode ?? args.mode, check.tool, text, verdict, {
      kinds: args.kinds ?? undefined,
      hardDeny: args.hard_deny ?? undefined,
      root,
    }));
  }
  const same = JSON.stringify(args) === JSON.stringify(before);
  console.log(JSON.stringify(same ? { result: outcomes } : { error: "driver: the function changed its input" }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
