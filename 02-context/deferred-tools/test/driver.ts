// Test driver: reads a scenario input on stdin, makes each call in turn, prints every result.
// Each call passes on the "loaded" names of the one before. `arguments` is the JSON string a model
// would send; an object is written out as compact JSON, and null means no call (the first request).

import { readFileSync } from "node:fs";
import { deferredTools } from "../deferred_tools.ts";

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  const before = structuredClone(args);
  let loaded: string[] = args.loaded ?? [];
  const results = [];
  for (const call of args.calls) {
    const text = call === null || typeof call === "string" ? call : JSON.stringify(call);
    const state = deferredTools(args.tools, loaded, text, {
      keep: args.keep ?? [],
      maxLoaded: args.max_loaded ?? 10,
      maxResults: args.max_results ?? 5,
    });
    loaded = state.loaded;
    results.push(state);
  }
  const same = JSON.stringify(args) === JSON.stringify(before);
  console.log(JSON.stringify(same ? { result: results } : { error: "driver: the function changed its input" }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
