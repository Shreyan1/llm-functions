// Test driver: reads a scenario input on stdin, runs goal with the real agentLoop and a scripted check.

import { readFileSync } from "node:fs";
import { goal, judge } from "../goal.ts";
import type { CheckResult } from "../goal.ts";
import { agentLoop } from "../../../01-loop/agent-loop/agent_loop.ts";
import { fromEnv } from "../../../00-start-here/client/llm.ts";
import type { Message } from "../../../00-start-here/client/llm.ts";

const args = JSON.parse(readFileSync(0, "utf8"));
const before = structuredClone(args);
const files: Record<string, string> = { ...(args.fake_files ?? {}) };
const llm = fromEnv();
let checksDone = 0;

/** read_file and write_file work on the in-memory files. */
function fakeTool(name: string, argumentsText: string): string {
  let values: unknown = null;
  try {
    values = JSON.parse(argumentsText);
  } catch {
    values = null;
  }
  const v = (typeof values === "object" && values !== null && !Array.isArray(values) ? values : {}) as Record<
    string,
    unknown
  >;
  if (typeof v.path !== "string") return "error: arguments must be a JSON object with a path";
  const path = v.path;
  if (name === "read_file") return Object.hasOwn(files, path) ? files[path] : "error: no such file";
  if (name === "write_file" && typeof v.content === "string") {
    files[path] = v.content;
    return "ok";
  }
  return "error: unknown tool or missing content";
}

function runTools(message: Message): Message[] {
  return (message.tool_calls ?? []).map((c) => ({
    role: "tool",
    tool_call_id: c.id,
    content: fakeTool(c.function.name, c.function.arguments),
  }));
}

/** A judge, a file check, or the next scripted result (the last one repeats). */
async function check(messages: Message[]): Promise<CheckResult> {
  if ("condition" in args) return judge(messages, llm, args.condition);
  if ("file_check" in args) {
    const { path, want } = args.file_check;
    if (!Object.hasOwn(files, path)) return { met: false, output: path + " does not exist." };
    const got = files[path].trim();
    if (got === want) return { met: true, output: path + " contains the right answer." };
    return { met: false, output: path + ' contains "' + got + '", which is wrong.' };
  }
  const checks = args.checks;
  const result = checks[Math.min(checksDone, checks.length - 1)];
  checksDone += 1;
  if ("error" in result) throw new Error(result.error);
  return result;
}

async function runAgent(messages: Message[], turnsLeft: number) {
  if (args.broken_agent) return { messages } as { messages: Message[]; turns: number };
  return agentLoop(messages, llm, args.tools ?? [], runTools, { maxTurns: turnsLeft });
}

try {
  const result = await goal(args.messages, runAgent, check, {
    maxRounds: args.max_rounds ?? 5,
    maxTurns: args.max_turns ?? 100,
  });
  const same = JSON.stringify(args) === JSON.stringify(before);
  console.log(JSON.stringify(same ? { result } : { error: "driver: the function changed its input" }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
