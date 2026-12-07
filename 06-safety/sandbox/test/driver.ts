// Test driver: reads a scenario input on stdin, calls sandboxCommand or findSandbox, prints the result.
//
// Two kinds of input:
//   {command, policy, platform, tool, shell?}   build the wrapped argument list (no sandbox needed)
//   {platform, search_path}                     look for the sandbox program in a search path

import { readFileSync } from "node:fs";
import { findSandbox, sandboxCommand } from "../sandbox.ts";

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  const before = structuredClone(args);
  const result = "search_path" in args
    ? { tool: findSandbox(args.platform, args.search_path) }
    : sandboxCommand(args.command, args.policy, args.platform, args.tool, args.shell ?? "/bin/bash");
  const same = JSON.stringify(args) === JSON.stringify(before);
  console.log(JSON.stringify(same ? { result } : { error: "driver: the function changed its input" }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
