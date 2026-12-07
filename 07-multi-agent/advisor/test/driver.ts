// Test driver: reads a scenario input on stdin, calls advisor, prints the result.
//
// Two kinds of input:
//   {tool: true}                                           the tool definition for the working model
//   {arguments, messages, calls_used, max_calls?, ...}     one advisor call

import { readFileSync } from "node:fs";
import { advisor, advisorTool } from "../advisor.ts";
import { fromEnv } from "../../../00-start-here/client/llm.ts";

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  const before = structuredClone(args);
  const result = "tool" in args
    ? advisorTool()
    : await advisor(args.arguments, args.messages ?? [], fromEnv(), args.calls_used ?? 0, {
      maxCalls: args.max_calls ?? 3,
      maxContextChars: args.max_context_chars ?? 8000,
      maxAnswerChars: args.max_answer_chars ?? 1500,
    });
  const same = JSON.stringify(args) === JSON.stringify(before);
  console.log(JSON.stringify(same ? { result } : { error: "driver: the function changed its input" }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
