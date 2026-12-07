// Test driver: reads a scenario input on stdin, calls prefixReport (and normaliseRequest), prints the result.
// With "normalise": true, both requests are normalised first and the normalised current request is
// also printed as compact JSON text, so the key order can be checked.

import { readFileSync } from "node:fs";
import { normaliseRequest, prefixReport } from "../cache_friendly_prefix.ts";

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  const before = structuredClone(args);
  let previous = args.previous;
  let current = args.current;
  const result: Record<string, unknown> = {};
  if (args.normalise) {
    previous = normaliseRequest(previous);
    current = normaliseRequest(current);
    result.current_json = JSON.stringify(current);
  }
  result.report = prefixReport(previous, current);
  const same = JSON.stringify(args) === JSON.stringify(before);
  console.log(JSON.stringify(same ? { result } : { error: "driver: the function changed its input" }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
