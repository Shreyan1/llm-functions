// Test driver: reads a scenario input on stdin, runs the scripted MCP server, calls its tools, prints the result.
//
// Two kinds of input. "plan" tells test/mcp_server.py how to behave (see that file), so no real server is needed.
//   {plan, server?, command?, env?, timeout?, max_line_bytes?, max_chars?, calls?}
//       connect, run each call {name, arguments} in turn, close; report the tools, results and how it closed
//   {plan, task}   give the model the server's tools and a task; run its calls for up to four rounds

import { readFileSync } from "node:fs";
import { isDeepStrictEqual } from "node:util";
import { mcpCall, mcpClose, mcpConnect } from "../mcp.ts";
import type { McpSession } from "../mcp.ts";
import { fromEnv } from "../../../00-start-here/client/llm.ts";
import type { LLM, Message } from "../../../00-start-here/client/llm.ts";

const SYSTEM = "You are a helpful assistant. Use the tools to look things up. Answer in one short sentence.";
const SERVER = import.meta.dirname + "/mcp_server.py";

/** One call: {text} or {failed} with the error text, which is written for the model. */
async function callTool(session: McpSession, name: string, args: string, maxChars: number) {
  try {
    return { text: await mcpCall(session, name, args, maxChars) };
  } catch (e) {
    return { failed: e instanceof Error ? e.message : String(e) };
  }
}

async function runLive(task: string, session: McpSession, llm: LLM): Promise<Record<string, unknown>> {
  let messages: Message[] = [{ role: "system", content: SYSTEM }, { role: "user", content: task }];
  const called: string[] = [];
  for (let round = 0; round < 4; round++) {
    const message = (await llm(messages, session.tools)).message;
    const calls = message.tool_calls ?? [];
    if (calls.length === 0) return { answer: message.content, called };
    messages = [...messages, message];
    for (const call of calls) {
      called.push(call.function.name);
      const outcome = await callTool(session, call.function.name, call.function.arguments, 10000);
      messages.push({ role: "tool", tool_call_id: call.id, content: outcome.text ?? outcome.failed ?? "" });
    }
  }
  return { answer: "", called };
}

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  const before = structuredClone(args);
  const command = args.command ?? ["python3", SERVER, JSON.stringify(args.plan ?? {})];
  const session = await mcpConnect(args.server ?? "demo", command,
    { env: args.env, timeout: args.timeout ?? 10, maxLineBytes: args.max_line_bytes ?? 1048576 });
  let result: Record<string, unknown>;
  if ("task" in args) {
    result = await runLive(args.task, session, fromEnv());
  } else {
    const results = [];
    for (const call of args.calls ?? []) {
      results.push(await callTool(session, call.name, call.arguments, args.max_chars ?? 10000));
    }
    result = { version: session.version, tools: session.tools, skipped: session.skipped, results };
  }
  result.closed = await mcpClose(session);
  const changed = !isDeepStrictEqual(args, before);
  console.log(JSON.stringify(changed ? { error: "driver: the function changed its input" } : { result }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
