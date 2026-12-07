// Test driver: reads a scenario input on stdin, runs subagent with fake tools, prints the result.
//
// Two kinds of input:
//   {tool: true, tools}                                   the tool definition for the main model
//   {arguments, tools, fake_files, max_turns?, ...}       run the subagent on one call's arguments

import { readFileSync } from "node:fs";
import { isDeepStrictEqual } from "node:util";
import { SYSTEM, subagent, subagentTool } from "../subagent.ts";
import { fromEnv } from "../../../00-start-here/client/llm.ts";
import type { Message } from "../../../00-start-here/client/llm.ts";

const args = JSON.parse(readFileSync(0, "utf8"));
const before = structuredClone(args);
const fakeFiles: Record<string, string> = args.fake_files ?? {};

/** read_file looks the path up in fake_files; add adds two integers; anything else is unknown. */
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
    if (Number.isInteger(v.a) && Number.isInteger(v.b)) {
      return String((v.a as number) + (v.b as number));
    }
    return "error: a and b must be integers";
  }
  return "error: the runner ran unknown tool " + name;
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

try {
  let result: unknown;
  if ("tool" in args) {
    result = subagentTool(args.tools ?? []);
  } else {
    result = await subagent(args.arguments, fromEnv(), args.tools ?? [], runTools, {
      system: args.system ?? SYSTEM,
      maxTurns: args.max_turns ?? 10,
      maxAnswerChars: args.max_answer_chars ?? 4000,
    });
  }
  const changed = !isDeepStrictEqual(args, before);
  console.log(JSON.stringify(changed ? { error: "driver: the function changed its input" } : { result }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
