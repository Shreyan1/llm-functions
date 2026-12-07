// Test driver: reads a scenario input on stdin, calls recap, prints the result.

import { readFileSync } from "node:fs";
import { EDIT_TOOLS, recap, SHELL_TOOLS } from "../recap.ts";
import { fromEnv } from "../../../00-start-here/client/llm.ts";

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  const before = structuredClone(args);
  const result = await recap(args.messages, fromEnv(), {
    maxWords: args.max_words ?? 30,
    maxInputChars: args.max_input_chars ?? 12000,
    editTools: args.edit_tools ?? EDIT_TOOLS,
    shellTools: args.shell_tools ?? SHELL_TOOLS,
  });
  const same = JSON.stringify(args) === JSON.stringify(before);
  console.log(JSON.stringify(same ? { result } : { error: "driver: the function changed its input" }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
