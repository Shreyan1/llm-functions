// Test driver: builds fake tools from the input table, runs the tool calls, prints the results.
// With "request" in the input it first asks the model (live cases); otherwise the
// assistant message comes from the input.

import { readFileSync } from "node:fs";
import { runToolCalls } from "../tool_calling.ts";
import { fromEnv } from "../../../00-start-here/client/llm.ts";

type Args = { [key: string]: unknown };
type Handler = (args: Args) => string;

// read_file: a table of files. add: a + b. echo: returns text.
// show_args: the arguments as JSON. fail: always errors with the given text.
function makeHandlers(table: { [name: string]: unknown }): { [name: string]: Handler } {
  const handlers: { [name: string]: Handler } = {};
  for (const [name, setting] of Object.entries(table)) {
    if (name === "read_file") {
      const files = setting as { [path: string]: string };
      handlers[name] = (args) => {
        const path = args.path as string;
        if (!Object.hasOwn(files, path)) {
          throw new Error("no such file: " + path);
        }
        return files[path];
      };
    } else if (name === "add") {
      handlers[name] = (args) => String((args.a as number) + (args.b as number));
    } else if (name === "echo") {
      handlers[name] = (args) => args.text as string;
    } else if (name === "show_args") {
      handlers[name] = (args) => JSON.stringify(args);
    } else if (name === "fail") {
      handlers[name] = () => {
        throw new Error(setting as string);
      };
    }
  }
  return handlers;
}

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  const result: { [key: string]: unknown } = {};
  let message = args.message;
  if ("request" in args) {
    message = (await fromEnv()([{ role: "user", content: args.request }], args.tools)).message;
    result.reply = message;
  }
  const before = structuredClone([args, message]);
  result.messages = await runToolCalls(message, args.tools, makeHandlers(args.handlers), {
    maxResultChars: args.max_result_chars ?? 8000,
  });
  const same = JSON.stringify([args, message]) === JSON.stringify(before);
  console.log(JSON.stringify(same ? { result } : { error: "driver: the function changed its input" }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
