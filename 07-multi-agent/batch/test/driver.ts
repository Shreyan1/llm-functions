// Test driver: reads a scenario input on stdin, runs batch with a model worker or a fake one, prints the result.
//
// Three kinds of input:
//   {tool: true, max_items?}                          the tool definition for the main model
//   {arguments, concurrency?, ...}                    each item is one model request (system + task)
//   {arguments, fake: [[key, answer]], barrier?, ...}  no model: the first key found in the task
//       picks the answer ("raise: why" fails the item); with barrier: n, n items must be in flight
//       at once before any answers, and the result gains peak_in_flight.

import { readFileSync } from "node:fs";
import { isDeepStrictEqual } from "node:util";
import { batch, batchTool } from "../batch.ts";
import { fromEnv } from "../../../00-start-here/client/llm.ts";

const WORKER_SYSTEM = "You do one small task. Reply with the answer only, in plain text.";

const args = JSON.parse(readFileSync(0, "utf8"));
const before = structuredClone(args);
const llm = fromEnv();
const fake: [string, string][] = args.fake ?? [];
const flight = { now: 0, peak: 0 };
let waiting: (() => void)[] = []; // the barrier: items waiting for the rest of their group

async function modelWorker(task: string): Promise<string> {
  const reply = await llm([{ role: "system", content: WORKER_SYSTEM }, { role: "user", content: task }], null);
  return reply.message.content;
}

async function fakeWorker(task: string): Promise<string> {
  flight.now++;
  flight.peak = Math.max(flight.peak, flight.now);
  try {
    if (args.barrier) {
      await new Promise<void>((resolve) => {
        waiting.push(resolve);
        if (waiting.length === args.barrier) {
          waiting.forEach((release) => release());
          waiting = [];
        }
      });
    }
    const found = fake.find(([key]) => task.includes(key));
    const answer = found ? found[1] : "no fake answer";
    if (answer.startsWith("raise: ")) throw new Error(answer.slice("raise: ".length));
    return answer;
  } finally {
    flight.now--;
  }
}

try {
  let result: unknown;
  if ("tool" in args) {
    result = batchTool(args.max_items ?? 10);
  } else {
    const out = await batch(args.arguments, "fake" in args ? fakeWorker : modelWorker, {
      concurrency: args.concurrency ?? 1,
      maxItems: args.max_items ?? 10,
      maxResultChars: args.max_result_chars ?? 1000,
    });
    result = args.barrier ? { ...out, peak_in_flight: flight.peak } : out;
  }
  const changed = !isDeepStrictEqual(args, before);
  console.log(JSON.stringify(changed ? { error: "driver: the function changed its input" } : { result }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
