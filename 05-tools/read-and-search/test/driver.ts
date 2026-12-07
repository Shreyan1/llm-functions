// Test driver: reads a scenario input on stdin, calls readAndSearch, prints the result.
//
// Three kinds of input:
//   {tool: true}                                      the three tool definitions
//   {name, arguments, root?, max_lines?, ...}         run one tool call (no model)
//   {messages}                                        give the model the tools and run its calls, for at most
//                                                     four rounds, until it answers in text
// "write_bytes" writes raw bytes first, for files that are not valid UTF-8.

import { readFileSync, writeFileSync } from "node:fs";
import { isDeepStrictEqual } from "node:util";
import { readAndSearch, readAndSearchTools } from "../read_and_search.ts";
import { fromEnv } from "../../../00-start-here/client/llm.ts";
import type { LLM, Message } from "../../../00-start-here/client/llm.ts";

async function runModel(start: Message[], llm: LLM): Promise<Record<string, unknown>> {
  let messages = start;
  const calls: string[] = [];
  for (const roundNumber of [1, 2, 3, 4]) {
    const message = (await llm(messages, readAndSearchTools())).message;
    if (!message.tool_calls || message.tool_calls.length === 0) {
      return { rounds: roundNumber, calls, answer: message.content || "" };
    }
    messages = [...messages, message];
    for (const call of message.tool_calls) {
      calls.push(call.function.name);
      let text: string;
      try {
        text = readAndSearch(call.function.name, call.function.arguments);
      } catch (e) {
        text = e instanceof Error ? e.message : String(e); // the error text is written for the model
      }
      messages = [...messages, { role: "tool", tool_call_id: call.id, content: text }];
    }
  }
  return { rounds: 4, calls, failed: "the model did not answer within four rounds" };
}

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  for (const [name, values] of Object.entries(args.write_bytes ?? {})) {
    writeFileSync(name, Buffer.from(values as number[]));
  }
  const before = structuredClone(args);
  let result: unknown;
  if ("tool" in args) {
    result = readAndSearchTools();
  } else if ("messages" in args) {
    result = await runModel(args.messages, fromEnv());
  } else {
    result = readAndSearch(args.name, args.arguments, { root: args.root, maxLines: args.max_lines,
      maxBytes: args.max_bytes, maxResults: args.max_results, maxFiles: args.max_files });
  }
  const changed = !isDeepStrictEqual(args, before);
  console.log(JSON.stringify(changed ? { error: "driver: the function changed its input" } : { result }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
