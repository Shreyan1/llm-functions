// Test driver: reads a scenario input on stdin, handles each event in turn, prints every result.
// Each event passes on the state of the one before. An event is null (no event), {"call": tool call}
// or {"approve": bool, "feedback"?}. A call's arguments written as an object are sent as compact JSON.

import { readFileSync } from "node:fs";
import { planMode } from "../plan_mode.ts";

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  const before = structuredClone(args);
  let state = args.state;
  const results = [];
  for (const event of args.events) {
    let call = event?.call ?? null;
    const given = call?.function?.arguments ?? "";
    if (call !== null && typeof given !== "string") {
      call = { ...call, function: { ...call.function, arguments: JSON.stringify(given) } };
    }
    const r = planMode(state, args.tools, args.read_only, {
      call,
      approve: event?.approve ?? null,
      feedback: event?.feedback ?? "",
      maxPlanChars: args.max_plan_chars ?? 8000,
    });
    state = r.state;
    results.push(r);
  }
  const same = JSON.stringify(args) === JSON.stringify(before);
  console.log(JSON.stringify(same ? { result: results } : { error: "driver: the function changed its input" }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
