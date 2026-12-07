// Test driver: builds fake models over the scripted server, runs the steps through modelSwitch, prints the result.

import { readFileSync } from "node:fs";
import { modelCommand, modelSwitch } from "../model_switch.ts";
import type { Session } from "../model_switch.ts";
import { fromEnv, makeLlm } from "../../../00-start-here/client/llm.ts";
import type { LLM, Message, Reply } from "../../../00-start-here/client/llm.ts";

type Spec = { name: string; url?: string; script?: (string | null)[]; keep?: string };
type Step = { command?: string; set_active?: string; keep_last?: number; user?: string; tool?: string };

const args = JSON.parse(readFileSync(0, "utf8"));
const before = structuredClone(args);
const server = fromEnv();

// Raises each scripted error in turn (null: answer), then answers from the scripted server.
// "url" uses the real client at that address instead. "keep" puts the reasoning back into the
// message, as a client for an API that wants it back would: "field" or "think".
function fakeModel(spec: Spec): LLM {
  if (spec.url !== undefined) return makeLlm(spec.url, spec.name);
  const script = [...(spec.script ?? [])];
  return async (messages, tools) => {
    const step = script.length > 0 ? script.shift() : null;
    if (step !== null && step !== undefined) throw new Error(step);
    const reply: Reply = await server(messages, tools);
    const message: Message & { reasoning_content?: string } = { ...reply.message };
    if (reply.reasoning && spec.keep === "field") message.reasoning_content = reply.reasoning;
    if (reply.reasoning && spec.keep === "think") {
      message.content = "<think>" + reply.reasoning + "</think>" + message.content;
    }
    return { ...reply, message };
  };
}

try {
  const models: [string, LLM][] = (args.models as Spec[]).map((spec) => [spec.name, fakeModel(spec)]);
  const session: Session = structuredClone(args.session);
  const llm = modelSwitch(models, session);
  let convo: Message[] = [...(args.messages ?? [])];
  const turns: unknown[] = [];
  for (const step of (args.steps ?? []) as Step[]) {
    if (step.command !== undefined) {
      turns.push({ command: modelCommand(step.command, models, session) });
      continue;
    }
    if (step.set_active !== undefined) {
      session.active = step.set_active;
      continue;
    }
    if (step.keep_last !== undefined) { // what compaction does to the list: system message + the last few
      convo = [...convo.slice(0, 1), ...convo.slice(convo.length - step.keep_last)];
      continue;
    }
    if (step.user !== undefined) convo.push({ role: "user", content: step.user });
    if (step.tool !== undefined) {
      for (const c of convo[convo.length - 1].tool_calls ?? []) {
        convo.push({ role: "tool", tool_call_id: c.id, content: step.tool });
      }
    }
    const tools = args.tools && args.tools.length > 0 ? args.tools : null;
    const reply = await llm(convo, tools);
    convo.push(reply.message);
    turns.push({ model: reply.model, content: reply.message.content });
  }
  const changed = JSON.stringify(args) !== JSON.stringify(before);
  const out = { result: { turns, messages: convo, session } };
  console.log(JSON.stringify(changed ? { error: "driver: the function changed its input" } : out));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
