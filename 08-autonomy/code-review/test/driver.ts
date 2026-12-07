// Test driver: reads a scenario input on stdin, calls codeReview, prints the review.
// A diff given as a list of lines is joined with "\n".

import { readFileSync } from "node:fs";
import { codeReview } from "../code_review.ts";
import { fromEnv } from "../../../00-start-here/client/llm.ts";

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  const before = structuredClone(args);
  const diff = Array.isArray(args.diff) ? args.diff.join("\n") : (args.diff ?? "");
  const review = await codeReview(diff, fromEnv(), {
    maxChunkChars: args.max_chunk_chars ?? 12000,
    maxFindings: args.max_findings ?? 20,
    verify: args.verify ?? false,
  });
  const same = JSON.stringify(args) === JSON.stringify(before);
  console.log(JSON.stringify(same ? { result: review } : { error: "driver: the function changed its input" }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
