// Test driver: reads a scenario input on stdin, runs agentLoop with fake tools, prints the result.

import { readFileSync } from "node:fs";
import { agentLoop } from "../agent_loop.ts";
import { fromEnv } from "../../../00-start-here/client/llm.ts";
import type { Message } from "../../../00-start-here/client/llm.ts";

const args = JSON.parse(readFileSync(0, "utf8"));
const before = structuredClone(args);
const fakeFiles: Record<string, string> = args.fake_files ?? {};

/** read_file looks the path up in fake_files; add adds two integers. */
function fakeTool(name: string, argumentsText: string): string {
  let values: unknown = null;
  try {
    values = JSON.parse(argumentsText);
  } catch {
    values = null;
  }
  if (typeof values !== "object" || values === null || Array.isArray(values)) {
    return "error: arguments are not a JSON object";
  }
  const v = values as Record<string, unknown>;
  if (name === "read_file") {
    const path = v.path;
    if (typeof path === "string" && Object.hasOwn(fakeFiles, path)) {
      return fakeFiles[path];
    }
    return "error: no such file";
  }
  if (name === "add") {
    const a = v.a;
    const b = v.b;
    if (Number.isInteger(a) && Number.isInteger(b)) {
      return String((a as number) + (b as number));
    }
    return "error: a and b must be integers";
  }
  return "error: unknown tool " + name;
}

function runTools(message: Message): Message[] {
  let results: Message[] = [];
  for (const call of message.tool_calls ?? []) {
    const name = call.function.name;
    if (name === args.crash_on) {
      throw new Error("fake runner crashed on " + name);
    }
    results.push({ role: "tool", tool_call_id: call.id, content: fakeTool(name, call.function.arguments) });
  }
  if (args.drop_last_result) {
    results = results.slice(0, -1);
  }
  return results;
}

/** Replace every tool result except the latest ones with a short marker. */
function clearOldToolResults(messages: Message[]): Message[] {
  let keepFrom = messages.length;
  while (keepFrom > 0 && messages[keepFrom - 1].role === "tool") {
    keepFrom -= 1;
  }
  return messages.map((m, i) => (i < keepFrom && m.role === "tool" ? { ...m, content: "[cleared]" } : m));
}

try {
  const result = await agentLoop(args.messages, fromEnv(), args.tools ?? [], runTools, {
    maxTurns: args.max_turns ?? 20,
    beforeTurn: args.before_turn === "clear_old_tool_results" ? clearOldToolResults : undefined,
  });
  const changed = JSON.stringify(args) !== JSON.stringify(before);
  console.log(JSON.stringify(changed ? { error: "driver: the function changed its input" } : { result }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
