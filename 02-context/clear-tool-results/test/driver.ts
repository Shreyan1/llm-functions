// Test driver: reads a scenario input on stdin, calls clearToolResults, prints the result.
// With a "question" in the input it also asks the model that question about the
// cleared conversation (live cases only; scripted cases leave it out).

import { readFileSync } from "node:fs";
import { clearToolResults } from "../clear_tool_results.ts";
import { fromEnv } from "../../../00-start-here/client/llm.ts";

function size(messages: { content?: string }[]): number {
  return messages.reduce((sum, m) => sum + Array.from(m.content ?? "").length, 0);
}

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  const before = structuredClone(args);
  const result: Record<string, unknown> = clearToolResults(args.messages, {
    keepRecent: args.keep_recent ?? 3,
    minChars: args.min_chars ?? 200,
    minBatchChars: args.min_batch_chars ?? 2000,
    excludeTools: args.exclude_tools ?? [],
  });
  if ("question" in args) {
    const old = result.messages as { role: string; content: string }[];
    const request = [...old, { role: "user", content: args.question }];
    result.request_chars_before = size(args.messages) + Array.from(args.question as string).length;
    result.request_chars = size(request);
    result.answer = (await fromEnv()(request, null)).message.content;
  }
  const same = JSON.stringify(args) === JSON.stringify(before);
  console.log(JSON.stringify(same ? { result } : { error: "driver: the function changed its input" }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
