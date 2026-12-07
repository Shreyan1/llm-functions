// Test driver: maps a level to request fields; with "messages", also sends one request with those fields
// merged in (to the fake model, or a real one), and checks the reply with checkReply.

import { readFileSync } from "node:fs";
import { checkReply, effort } from "../effort.ts";
import { normalise } from "../../../00-start-here/client/llm.ts";

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  const before = structuredClone(args);
  const settings = effort(args.level, args.server, args.max_output, {
    answerTokens: args.answer_tokens ?? 1024,
    thinkingMode: args.thinking_mode ?? "optional",
  });
  const result: Record<string, unknown> = { settings };
  if (args.messages !== undefined) {
    // The client sends a fixed body, so the driver posts its own with the fields merged in.
    const body = { model: process.env.LLM_MODEL ?? "local", messages: args.messages, temperature: 0,
      stream: false, ...settings.fields };
    const base = (process.env.LLM_BASE_URL ?? "http://localhost:8080/v1").replace(/\/+$/, "");
    const response = await fetch(base + "/chat/completions", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    const reply = normalise(await response.json(), { calls: 0 });
    checkReply(reply);
    result.reply = reply;
  }
  const same = JSON.stringify(args) === JSON.stringify(before);
  console.log(JSON.stringify(same ? { result } : { error: "driver: the function changed its input" }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
