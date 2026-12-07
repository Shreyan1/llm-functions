// Test driver: reads a scenario input on stdin, calls sessionTitle or renameTitle, prints the result.

import { readFileSync } from "node:fs";
import { renameTitle, sessionTitle } from "../session_title.ts";
import { fromEnv } from "../../../00-start-here/client/llm.ts";

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  const before = structuredClone(args);
  const result =
    args.op === "rename"
      ? renameTitle(args.text, args.max_chars ?? 50)
      : await sessionTitle(args.request, fromEnv(), {
          firstReply: args.first_reply ?? "",
          maxWords: args.max_words ?? 6,
          maxChars: args.max_chars ?? 50,
        });
  const same = JSON.stringify(args) === JSON.stringify(before);
  console.log(JSON.stringify(same ? { result } : { error: "driver: the function changed its input" }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
