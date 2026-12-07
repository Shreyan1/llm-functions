// Test driver: reads a scenario input on stdin, runs headless around the real agentLoop with fake tools,
// a fake clock and a permission table, and prints the report and the events.

import { readFileSync } from "node:fs";
import { headless } from "../headless.ts";
import { agentLoop } from "../../../01-loop/agent-loop/agent_loop.ts";
import { fromEnv } from "../../../00-start-here/client/llm.ts";
import type { Message } from "../../../00-start-here/client/llm.ts";

const args = JSON.parse(readFileSync(0, "utf8"));
const before = structuredClone(args);
const files: Record<string, string> = { ...(args.fake_files ?? {}) };
const events: Record<string, unknown>[] = [];
let ticks = 0;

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
  return (message.tool_calls ?? []).map((c) => {
    if (c.function.name === args.crash_on) throw new Error("fake runner crashed on " + c.function.name);
    return { role: "tool", tool_call_id: c.id, content: fakeTool(c.function.name, c.function.arguments) };
  });
}

/** Each reading is `tick` seconds after the one before, starting at 0. */
function clock(): number {
  const now = ticks * (args.tick ?? 1);
  ticks += 1;
  return now;
}

type Llm = Parameters<typeof agentLoop>[1];
type Run = Parameters<typeof agentLoop>[3];
async function runAgent(messages: Message[], llm: Llm, run: Run) {
  if (args.broken_agent) return { messages };
  return agentLoop(messages, llm, args.tools ?? [], run, { maxTurns: args.agent_max_turns ?? 100 });
}

const permission = (name: string) => (args.permissions ?? {})[name] ?? "ask";

try {
  const report = await headless(args.messages, runAgent, fromEnv(), runTools, permission, clock, {
    maxTurns: args.max_turns ?? 50,
    maxSeconds: args.max_seconds ?? 600,
    maxRefusals: args.max_refusals ?? 3,
    onEvent: args.events ? (e) => events.push(e) : undefined,
  });
  const same = JSON.stringify(args) === JSON.stringify(before);
  const out = same ? { result: { report, events } } : { error: "driver: the function changed its input" };
  console.log(JSON.stringify(out));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
