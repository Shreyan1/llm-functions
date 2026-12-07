// Test driver: reads a scenario input on stdin, calls editFile, prints the result.
//
// Two kinds of input:
//   {path, old, new, replace_all?, root?}   call editFile directly (no model)
//   {path, task}                            give the model the file and the tool, apply its
//                                           call; on an error, feed it back once (one retry round)
// "write_bytes" writes raw bytes first, for files that are not valid UTF-8.
// "mode" (octal text) sets the file's permissions first, and the result then reports them after the edit.

import { chmodSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { isDeepStrictEqual } from "node:util";
import { editFile, editFileTool } from "../edit_file.ts";
import { fromEnv } from "../../../00-start-here/client/llm.ts";
import type { LLM, Message, ToolCall } from "../../../00-start-here/client/llm.ts";

const SYSTEM = "You are a coding assistant. You change files only by calling the edit_file tool.";
const BAD_ARGUMENTS = "edit_file: the arguments must be a JSON object with the strings path, old_text and new_text.";

/** Run one tool call. Returns [ok, text for the model]. */
function applyCall(call: ToolCall): [boolean, string] {
  let parsed: unknown;
  try {
    parsed = JSON.parse(call.function.arguments);
  } catch {
    return [false, BAD_ARGUMENTS];
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) return [false, BAD_ARGUMENTS];
  const args = parsed as Record<string, unknown>;
  const { path, old_text, new_text } = args;
  if (typeof path !== "string" || typeof old_text !== "string" || typeof new_text !== "string") {
    return [false, BAD_ARGUMENTS];
  }
  try {
    return [true, editFile(path, old_text, new_text, { replaceAll: args.replace_all === true })];
  } catch (e) {
    return [false, e instanceof Error ? e.message : String(e)];
  }
}

async function runLive(args: { path: string; task: string }, llm: LLM): Promise<Record<string, unknown>> {
  const content = readFileSync(args.path, "utf8");
  let messages: Message[] = [
    { role: "system", content: SYSTEM },
    { role: "user", content: "Here is the file " + args.path + ":\n\n```\n" + content + "```\n\n" + args.task },
  ];
  let outcome = "the model did not call edit_file";
  for (const roundNumber of [1, 2]) { // the first attempt plus at most one retry
    const message = (await llm(messages, [editFileTool()])).message;
    const calls = message.tool_calls ?? [];
    if (calls.length === 0) {
      return { rounds: roundNumber, failed: "the model did not call edit_file" };
    }
    const [ok, text] = applyCall(calls[0]);
    outcome = text;
    if (ok) {
      return { rounds: roundNumber, message: outcome };
    }
    // Keep only the call we answered, so every tool call has its result.
    messages = [...messages, { ...message, tool_calls: calls.slice(0, 1) },
      { role: "tool", tool_call_id: calls[0].id, content: outcome }];
  }
  return { rounds: 2, failed: outcome };
}

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  for (const [name, values] of Object.entries(args.write_bytes ?? {})) {
    writeFileSync(name, Buffer.from(values as number[]));
  }
  const before = structuredClone(args);
  const root = args.root ?? ".";
  if ("mode" in args) chmodSync(resolve(root, args.path), parseInt(args.mode, 8));
  let result: Record<string, unknown>;
  if ("task" in args) {
    result = await runLive(args, fromEnv());
  } else {
    result = { message: editFile(args.path, args.old, args.new, { replaceAll: args.replace_all ?? false, root }) };
  }
  // Node does not translate newlines, so "\r\n" shows in the result.
  result.file = readFileSync(resolve(root, args.path), "utf8");
  if ("mode" in args) result.mode = (statSync(resolve(root, args.path)).mode & 0o777).toString(8);
  const changed = !isDeepStrictEqual(args, before);
  console.log(JSON.stringify(changed ? { error: "driver: the function changed its input" } : { result }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
