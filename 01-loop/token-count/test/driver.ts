// Test driver: reads a scenario input on stdin and prints the result.
// "fn" picks the call. Only "compare" uses the model (one call); the scripted
// scenarios use the other three and never touch it.

import { readFileSync } from "node:fs";
import { calibrate, contextReport, countTokens } from "../token_count.ts";
import { fromEnv } from "../../../00-start-here/client/llm.ts";

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  const before = structuredClone(args);
  let result: unknown;
  if (args.fn === "count") {
    result = countTokens(args.messages, args.tools ?? null, args.calibration ?? null);
  } else if (args.fn === "calibrate") {
    result = calibrate(args.estimated, args.reported);
  } else if (args.fn === "report") {
    result = contextReport(
      args.messages, args.tools ?? null, args.context_window,
      args.usage ?? null, args.calibration ?? null, args.usage_messages ?? 0,
    );
  } else if (args.fn === "compare") {
    const reply = await fromEnv()(args.messages, args.tools ?? null);
    const estimate = countTokens(args.messages, args.tools ?? null);
    const reported = reply.usage?.prompt_tokens ?? 0;
    result = {
      estimate,
      reported,
      within_factor: reported > 0 && estimate * 3 >= reported && estimate <= reported * 3,
    };
  } else {
    throw new Error("unknown fn " + String(args.fn));
  }
  const same = JSON.stringify(args) === JSON.stringify(before);
  console.log(JSON.stringify(same ? { result } : { error: "driver: the function changed its input" }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
