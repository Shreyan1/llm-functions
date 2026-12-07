// Test driver: reads a scenario input on stdin, calls shell, prints the result.
//
// Two kinds of input:
//   {command, cwd?, timeout?, max_bytes?, pid_file?}   call shell directly (no model)
//   {task}                                             give the model the tool and a task; run its
//                                                      calls for up to four rounds
// "pid_file": the command wrote a process id there; report whether that process is still alive, then delete it.

import { readFileSync, rmSync } from "node:fs";
import { isDeepStrictEqual } from "node:util";
import { DEFAULT_TIMEOUT, shell, shellTool } from "../shell.ts";
import { fromEnv } from "../../../00-start-here/client/llm.ts";
import type { LLM, Message, ToolCall } from "../../../00-start-here/client/llm.ts";

const SYSTEM = "You are a coding assistant. Use the shell tool to run commands. Answer in one short sentence.";
const BAD_ARGUMENTS = "shell: the arguments must be a JSON object with the string command.";

/** Run one tool call and return the text for the model, including an error's text. */
async function applyCall(call: ToolCall): Promise<string> {
  let parsed: unknown;
  try {
    parsed = JSON.parse(call.function.arguments);
  } catch {
    return BAD_ARGUMENTS;
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) return BAD_ARGUMENTS;
  const args = parsed as Record<string, unknown>;
  if (typeof args.command !== "string") return BAD_ARGUMENTS;
  try {
    return await shell(args.command, { cwd: ".", timeout: (args.timeout ?? DEFAULT_TIMEOUT) as number });
  } catch (e) {
    return e instanceof Error ? e.message : String(e);
  }
}

async function runLive(task: string, llm: LLM): Promise<Record<string, unknown>> {
  let messages: Message[] = [{ role: "system", content: SYSTEM }, { role: "user", content: task }];
  const results: string[] = [];
  for (let round = 0; round < 4; round++) {
    const message = (await llm(messages, [shellTool()])).message;
    const calls = message.tool_calls ?? [];
    if (calls.length === 0) return { answer: message.content, tool_results: results };
    messages = [...messages, message];
    for (const call of calls) {
      results.push(await applyCall(call));
      messages.push({ role: "tool", tool_call_id: call.id, content: results[results.length - 1] });
    }
  }
  return { answer: "", tool_results: results };
}

async function stillAlive(pidFile: string): Promise<boolean> {
  // Poll for up to two seconds: a stopped process may take a moment to be reaped.
  const pid = Number(readFileSync(pidFile, "utf8"));
  rmSync(pidFile);
  for (let i = 0; i < 40; i++) {
    try {
      process.kill(pid, 0);
    } catch {
      return false;
    }
    await new Promise((done) => setTimeout(done, 50));
  }
  return true;
}

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  const before = structuredClone(args);
  let result: Record<string, unknown>;
  if ("task" in args) {
    result = await runLive(args.task, fromEnv());
  } else {
    result = { text: await shell(args.command, { cwd: args.cwd ?? ".", timeout: args.timeout ?? DEFAULT_TIMEOUT,
      maxBytes: args.max_bytes ?? 10000 }) };
    if ("pid_file" in args) result.left_alive = await stillAlive(args.pid_file);
  }
  const changed = !isDeepStrictEqual(args, before);
  console.log(JSON.stringify(changed ? { error: "driver: the function changed its input" } : { result }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
