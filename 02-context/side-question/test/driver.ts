// Test driver: reads a scenario input on stdin, calls sideQuestion, prints the answer.

import { readFileSync } from "node:fs";
import { sideQuestion } from "../side_question.ts";
import { fromEnv } from "../../../00-start-here/client/llm.ts";

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  const before = structuredClone(args);
  const answer = await sideQuestion(args.messages, fromEnv(), args.question, args.tools ?? null);
  const same = JSON.stringify(args) === JSON.stringify(before);
  console.log(JSON.stringify(same ? { result: answer } : { error: "driver: the function changed its input" }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
