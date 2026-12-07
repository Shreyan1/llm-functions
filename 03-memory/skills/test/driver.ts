// Test driver: reads a scenario input on stdin, calls skills, then loadSkill for each call, prints the result.
// Input: {folders, max_index_chars?, max_skill_bytes?, calls?, remove?, messages?, write_bytes?}.
// A call that is not a string is written out as compact JSON. "remove" deletes files after the index is built.
// With "messages", the index joins the first (system) message and the model's load_skill calls are run.

import { readFileSync, rmSync, writeFileSync } from "node:fs";
import { loadSkill, skills } from "../skills.ts";
import { fromEnv } from "../../../00-start-here/client/llm.ts";

type Call = { function: { name: string; arguments: string } };

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  for (const [name, values] of Object.entries(args.write_bytes ?? {})) {
    writeFileSync(name, Buffer.from(values as number[]));
  }
  const before = structuredClone(args);
  const maxSkillBytes = args.max_skill_bytes ?? 20000;
  const found = skills(args.folders, { maxIndexChars: args.max_index_chars ?? 4000, maxSkillBytes });
  for (const path of args.remove ?? []) rmSync(path);
  let calls: string[] = (args.calls ?? []).map((c: unknown) => (typeof c === "string" ? c : JSON.stringify(c)));
  if (args.messages) {
    const first = args.messages[0];
    const messages = [{ ...first, content: first.content + "\n\n" + found.text }, ...args.messages.slice(1)];
    const reply = await fromEnv()(messages, found.tool ? [found.tool] : undefined);
    const toolCalls: Call[] = reply.message.tool_calls ?? [];
    calls = toolCalls.filter((c) => c.function.name === "load_skill").map((c) => c.function.arguments);
  }
  const loads = calls.map((c) => loadSkill(found.skills, c, { maxSkillBytes }));
  const same = JSON.stringify(args) === JSON.stringify(before);
  const out = same ? { result: { found, loads } } : { error: "driver: the function changed its input" };
  console.log(JSON.stringify(out));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
