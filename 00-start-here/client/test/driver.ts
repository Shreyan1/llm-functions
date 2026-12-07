// Test driver: makes each call in "calls" with one client and prints the replies.

import { readFileSync } from "node:fs";
import { isDeepStrictEqual } from "node:util";
import { fromEnv } from "../llm.ts";
import type { Message, Reply, Tool } from "../llm.ts";

type Call = { messages: Message[]; tools?: Tool[] };

try {
  const args = JSON.parse(readFileSync(0, "utf8")) as { calls: Call[] };
  const before = structuredClone(args);
  const llm = fromEnv();
  const replies: Reply[] = [];
  for (const call of args.calls) {
    replies.push(await llm(call.messages, call.tools));
  }
  const changed = !isDeepStrictEqual(args, before);
  console.log(JSON.stringify(changed ? { error: "driver: the function changed its input" } : { result: { replies } }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
