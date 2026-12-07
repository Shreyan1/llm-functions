// Test driver: reads a scenario input on stdin, runs loop with a fake clock, prints the result.
//
// Each run is one model call. If "statuses" is given, run n sees statuses[n] (the last one repeats)
// as a system message, standing in for the build or deploy being watched.

import { readFileSync } from "node:fs";
import { loop } from "../loop.ts";
import { fromEnv } from "../../../00-start-here/client/llm.ts";
import type { Message } from "../../../00-start-here/client/llm.ts";

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  const before = structuredClone(args);
  const llm = fromEnv();
  let clock: number = args.start ?? 1000;
  let calls = 0;
  const slept: number[] = [];
  const run = async (text: string): Promise<string> => {
    calls++;
    clock += args.run_seconds ?? 30; // each run takes this long on the fake clock
    if (args.broken_run) return JSON.parse("42"); // a run that breaks the contract
    let messages: Message[] = [{ role: "user", content: text }];
    const statuses: string[] = args.statuses ?? [];
    if (statuses.length) {
      const status = statuses[Math.min(calls, statuses.length) - 1];
      messages = [{ role: "system", content: "The latest build status is: " + status }, ...messages];
    }
    return (await llm(messages, null)).message.content;
  };
  const result = await loop(args.prompt, run, () => clock, (seconds: number) => {
    slept.push(seconds);
    clock += seconds;
  }, {
    interval: args.interval ?? 300, minInterval: args.min_interval ?? 60, maxInterval: args.max_interval ?? 3600,
    maxRuns: args.max_runs ?? 100, maxSeconds: args.max_seconds ?? 86400, maxFailures: args.max_failures ?? 3,
    doneMarker: args.done_marker ?? "LOOP_DONE", selfPaced: args.self_paced ?? false,
    noteChars: args.note_chars ?? 600,
  });
  const same = JSON.stringify(args) === JSON.stringify(before);
  const out = same ? { result: { ...result, slept } } : { error: "driver: the function changed its input" };
  console.log(JSON.stringify(out));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
