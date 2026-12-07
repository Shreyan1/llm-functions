// Test driver: reads a scenario input on stdin, calls taskList, prints the result.
//
// Three kinds of input:
//   {tool: true, max_tasks?}                 the tool definition
//   {arguments, previous?, max_tasks?}       call taskList directly (no model)
//   {messages, previous?}                    give the model the tool, apply its call;
//                                            on an error, feed it back once (one retry round)

import { readFileSync } from "node:fs";
import { isDeepStrictEqual } from "node:util";
import { taskList, taskListTool } from "../task_list.ts";
import { fromEnv } from "../../../00-start-here/client/llm.ts";
import type { LLM, Message } from "../../../00-start-here/client/llm.ts";

type Task = { content: string; status: string };

async function runModel(start: Message[], previous: Task[], llm: LLM): Promise<Record<string, unknown>> {
  let messages = start;
  let outcome = "the model did not call task_list";
  for (const roundNumber of [1, 2]) { // the first attempt plus at most one retry
    const message = (await llm(messages, [taskListTool()])).message;
    const calls = message.tool_calls ?? [];
    if (calls.length === 0) {
      return { rounds: roundNumber, failed: "the model did not call task_list" };
    }
    try {
      return { ...taskList(calls[0].function.arguments, { previous }), rounds: roundNumber };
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
  const maxTasks = args.max_tasks ?? 20;
  let result: unknown;
  if ("tool" in args) {
    result = taskListTool(maxTasks);
  } else if ("messages" in args) {
    result = await runModel(args.messages, args.previous ?? [], fromEnv());
  } else {
    result = taskList(args.arguments, { previous: args.previous ?? [], maxTasks });
  }
  const changed = !isDeepStrictEqual(args, before);
  console.log(JSON.stringify(changed ? { error: "driver: the function changed its input" } : { result }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
