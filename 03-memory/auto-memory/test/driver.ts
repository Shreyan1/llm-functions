// Test driver: reads a scenario input on stdin, calls autoMemory, prints the result.
//
// Four kinds of input:
//   {tool: true, max_notes?, max_chars?}             the tool definition
//   {prompt: path}                                   the text for the next session's prompt
//   {path, arguments, max_notes?, max_chars?}        call autoMemory directly (no model)
//   {path, messages}                                 give the model the tool, apply its call;
//                                                    on an error, feed it back once (one retry round)

import { readFileSync } from "node:fs";
import { isDeepStrictEqual } from "node:util";
import { autoMemory, autoMemoryTool, memoryPrompt } from "../auto_memory.ts";
import { fromEnv } from "../../../00-start-here/client/llm.ts";
import type { LLM, Message } from "../../../00-start-here/client/llm.ts";

async function runModel(start: Message[], path: string, llm: LLM): Promise<Record<string, unknown>> {
  let messages = start;
  let outcome = "the model did not call memory";
  for (const roundNumber of [1, 2]) { // the first attempt plus at most one retry
    const message = (await llm(messages, [autoMemoryTool()])).message;
    const calls = message.tool_calls ?? [];
    if (calls.length === 0) {
      return { rounds: roundNumber, failed: "the model did not call memory" };
    }
    try {
      return { ...autoMemory(path, calls[0].function.arguments), rounds: roundNumber };
    } catch (e) {
      outcome = e instanceof Error ? e.message : String(e);
    }
    // Keep only the call we answered, so every tool call has its result.
    messages = [...messages, { ...message, tool_calls: calls.slice(0, 1) },
      { role: "tool", tool_call_id: calls[0].id, content: outcome }];
  }
  return { rounds: 2, failed: outcome };
}

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  const before = structuredClone(args);
  const maxNotes = args.max_notes ?? 50;
  const maxChars = args.max_chars ?? 200;
  let result: unknown;
  if ("tool" in args) {
    result = autoMemoryTool(maxNotes, maxChars);
  } else if ("prompt" in args) {
    result = memoryPrompt(args.prompt);
  } else if ("messages" in args) {
    result = await runModel(args.messages, args.path, fromEnv());
  } else {
    result = autoMemory(args.path, args.arguments, { maxNotes, maxChars });
  }
  const changed = !isDeepStrictEqual(args, before);
  console.log(JSON.stringify(changed ? { error: "driver: the function changed its input" } : { result }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
