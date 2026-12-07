// Test driver: reads a scenario input on stdin, calls one of the functions, prints the result.
// Input: {op: "style", choice} | {op: "list", folder} | {op: "switch", prompt, current, choice}
//        | {op: "chat", core, turns: [{choice, user}]}, each with an optional max_bytes.
// "write_bytes": {path: [bytes]} writes files that cannot be given as text, before the call.
// "chat" builds the system prompt from the first turn's style, switches style on later turns,
// and sends the conversation to the model each turn, so the requests show the system prompt sent.

import { readFileSync, writeFileSync } from "node:fs";
import { listStyles, outputStyle, switchStyle } from "../output_style.ts";
import { fromEnv } from "../../../00-start-here/client/llm.ts";

type Turn = { choice: string; user: string };
type Message = { role: string; content: string };

async function chat(core: string, turns: Turn[], maxBytes: number) {
  const llm = fromEnv();
  const style = outputStyle(turns[0].choice, maxBytes);
  let prompt = core + "\n\n" + style.section;
  let section = style.section;
  const messages: Message[] = [{ role: "system", content: prompt }];
  const replies: string[] = [];
  const changed: boolean[] = [];
  for (const turn of turns) {
    if (messages.length > 1) {
      const next = switchStyle(prompt, section, turn.choice, maxBytes);
      prompt = next.prompt;
      section = next.section;
      changed.push(next.changed);
      messages[0] = { role: "system", content: prompt };
    }
    messages.push({ role: "user", content: turn.user });
    const reply = (await llm(messages, undefined)).message.content;
    messages.push({ role: "assistant", content: reply });
    replies.push(reply);
  }
  return { replies, changed };
}

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  for (const [name, values] of Object.entries(args.write_bytes ?? {})) {
    writeFileSync(name, Buffer.from(values as number[]));
  }
  const before = structuredClone(args);
  const maxBytes = args.max_bytes ?? 4000;
  let result: unknown;
  if (args.op === "style") result = outputStyle(args.choice, maxBytes);
  else if (args.op === "list") result = listStyles(args.folder, maxBytes);
  else if (args.op === "switch") result = switchStyle(args.prompt, args.current, args.choice, maxBytes);
  else result = await chat(args.core, args.turns, maxBytes);
  const same = JSON.stringify(args) === JSON.stringify(before);
  console.log(JSON.stringify(same ? { result } : { error: "driver: the function changed its input" }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
