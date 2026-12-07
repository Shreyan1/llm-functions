// Test driver: reads a scenario input on stdin, runs workflow with each step as a real subagent, prints the result.
//
// Input: {steps, tools, fake_files, max_steps?, max_carry_chars?, max_turns?, blank_step?}
// Each step runs as 07-multi-agent/subagent with fake tools; a subagent that gives no answer fails the step.

import { readFileSync } from "node:fs";
import { isDeepStrictEqual } from "node:util";
import { workflow } from "../workflow.ts";
import { SYSTEM, subagent, subagentTool } from "../../subagent/subagent.ts";
import { fromEnv } from "../../../00-start-here/client/llm.ts";
import type { Message } from "../../../00-start-here/client/llm.ts";

const args = JSON.parse(readFileSync(0, "utf8"));
const before = structuredClone(args);
const fakeFiles: Record<string, string> = args.fake_files ?? {};

// read_file looks the path up in fake_files.
function runTools(message: Message): Message[] {
  const results: Message[] = [];
  for (const call of message.tool_calls ?? []) {
    let path: unknown = null;
    try {
      path = JSON.parse(call.function.arguments)?.path;
    } catch {
      path = null;
    }
    const text = typeof path === "string" && Object.hasOwn(fakeFiles, path) ? fakeFiles[path] : "error: no such file";
    results.push({ role: "tool", tool_call_id: call.id, content: text });
  }
  return results;
}

try {
  const llm = fromEnv();
  const runStep = async (name: string, task: string): Promise<string> => {
    if (name === args.blank_step) return "  "; // a runner that returns only whitespace
    const parameters = subagentTool([]).function.parameters as { required: string[] };
    const key = parameters.required[0]; // the argument the subagent tool asks for
    const out = await subagent(JSON.stringify({ [key]: task }), llm, args.tools ?? [], runTools, {
      system: SYSTEM,
      maxTurns: args.max_turns ?? 4,
    });
    if (out.stop_reason !== "done" && out.stop_reason !== "max_turns") throw new Error(out.text);
    return out.text;
  };
  const result = await workflow(args.steps, runStep, {
    maxSteps: args.max_steps ?? 10,
    maxCarryChars: args.max_carry_chars ?? 4000,
  });
  const changed = !isDeepStrictEqual(args, before);
  console.log(JSON.stringify(changed ? { error: "driver: the function changed its input" } : { result }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
