// Test driver: reads a scenario input on stdin, calls probe, prints the result.

import { readFileSync } from "node:fs";
import { probe } from "../probe.ts";
import { fromEnv } from "../../../00-start-here/client/llm.ts";

try {
  JSON.parse(readFileSync(0, "utf8"));
  const result = await probe(fromEnv());
  console.log(JSON.stringify({ result }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
