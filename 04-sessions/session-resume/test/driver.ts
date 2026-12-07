// Test driver: reads a scenario input on stdin, runs the operations, prints the results.

import { isDeepStrictEqual } from "node:util";
import { readFileSync } from "node:fs";
import { appendCompaction, appendMessage, loadSession } from "../session_resume.ts";

type Message = Parameters<typeof appendMessage>[1];
type Operation = { op: string; path: string; message: Message; messages: Message[] };

const args = JSON.parse(readFileSync(0, "utf8"));
const before = structuredClone(args);
const results: unknown[] = [];
for (const op of args.operations as Operation[]) {
  try {
    if (op.op === "append_message") {
      appendMessage(op.path, op.message);
      results.push(null);
    } else if (op.op === "append_compaction") {
      appendCompaction(op.path, op.messages);
      results.push(null);
    } else {
      results.push(loadSession(op.path));
    }
  } catch (e) {
    results.push({ error: e instanceof Error ? e.message : String(e) });
  }
}
const changed = !isDeepStrictEqual(args, before);
console.log(JSON.stringify(changed ? { error: "driver: the function changed its input" } : { result: results }));
