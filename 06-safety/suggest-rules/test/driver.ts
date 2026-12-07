// Test driver: reads a scenario input on stdin, calls suggestRules, prints the result.
// The existing rules are checked with checkPermission from 06-safety/permission-rules.

import { readFileSync } from "node:fs";
import { isDeepStrictEqual } from "node:util";
import { suggestRules } from "../suggest_rules.ts";
import { checkPermission } from "../../permission-rules/permission_rules.ts";

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  const before = structuredClone(args);
  const root = args.root ?? "";
  const rules = args.rules ?? {};
  const result = suggestRules(args.sessions, (name, text) => checkPermission(name, text, rules, { root }), {
    root,
    minCount: args.min_count,
    minSessions: args.min_sessions,
    maxSessions: args.max_sessions,
    maxBytes: args.max_bytes,
  });
  const same = isDeepStrictEqual(args, before);
  console.log(JSON.stringify(same ? { result } : { error: "driver: the function changed its input" }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
