// loop - run the same prompt again and again on an interval until it reports done or a limit is reached.
//
//   const run = async (text: string) => (await agentLoop([{ role: "user", content: text }], llm, tools, runTools))...;
//   const out = await loop("Check whether the deploy finished.", run, now, sleep, { interval: 300 });
//   const out = await loop("Watch CI on PR 42.", run, now, sleep, { selfPaced: true });   // the reply picks the delay
//
// run(text) => reply text, throwing on failure. now() => seconds. sleep(seconds). Times are in seconds.
// Returns {status, runs, failures, reply, error, elapsed}.
// Independent reference code. Not the source of any product.

export type LoopResult = {
  status: string; runs: number; failures: number; reply: string; error: string; elapsed: number;
};
type Run = (text: string) => string | Promise<string>;
type Options = {
  interval?: number; minInterval?: number; maxInterval?: number; maxRuns?: number; maxSeconds?: number;
  maxFailures?: number; doneMarker?: string; selfPaced?: boolean; noteChars?: number;
};

const FIRST = "This is the first run.";
const PREVIOUS = "The previous run replied:\n";
const FAILED = "The previous run failed: ";
const DONE_RULE = (marker: string) =>
  "When the task is finished, or there is nothing left to watch, end your reply with a line that says only " +
  marker + ".";
const PACE_RULE = (lo: number, hi: number, interval: number) =>
  "Otherwise end your reply with a line that says WAIT and the number of seconds until the next run, " +
  `a whole number from ${lo} to ${hi}, for example WAIT ${interval}. Wait less while things are changing and ` +
  "longer while nothing is.";
const TRIM = " \t\r*_`."; // small models wrap a marker in bold or backticks, or end it with a full stop

export async function loop(
  prompt: string,
  run: Run,
  now: () => number,
  sleep: (seconds: number) => void | Promise<void>,
  {
    interval = 300, minInterval = 60, maxInterval = 3600, maxRuns = 100, maxSeconds = 86400, maxFailures = 3,
    doneMarker = "LOOP_DONE", selfPaced = false, noteChars = 600,
  }: Options = {},
): Promise<LoopResult> {
  // 1. Check the arguments, so a bad limit cannot make the loop run forever or not at all.
  if (!prompt.trim()) throw new Error("loop: the prompt is empty");
  if (!(1 <= minInterval && minInterval <= interval && interval <= maxInterval)) {
    throw new Error("loop: the intervals must satisfy 1 <= min_interval <= interval <= max_interval");
  }
  if (maxRuns < 1 || maxSeconds < 1 || maxFailures < 1) {
    throw new Error("loop: max_runs, max_seconds and max_failures must be at least 1");
  }
  const marker = trim(doneMarker);
  if (!marker || marker.includes("\n")) throw new Error("loop: done_marker must be one line of text");
  if (noteChars < 0) throw new Error("loop: note_chars must be 0 or more");
  let rules = DONE_RULE(marker);
  if (selfPaced) rules += "\n" + PACE_RULE(minInterval, maxInterval, interval);
  const start = now();
  let [runs, failures, streak] = [0, 0, 0];
  let [note, reply, error] = [FIRST, "", ""];

  while (runs < maxRuns) {
    // 2. The same prompt each time, with only a clipped note about the previous run, never the history.
    const text = `${prompt}\n\n---\nThis is run ${runs + 1} of at most ${maxRuns}. ${note}\n\n${rules}`;

    // 3. Run it. Runs never overlap, because the next one starts only after this one returns.
    runs++;
    let out: string | null;
    try {
      out = await run(text);
    } catch (e) {
      [out, error] = [null, e instanceof Error ? e.message : String(e)];
    }
    if (out !== null && typeof out !== "string") throw new Error("loop: run must return a string");
    if (out !== null && !out.trim()) {
      [out, error] = [null, `loop: run ${runs} returned an empty reply`]; // thinking ate the output
    }

    // 4. Read the result. Enough failures in a row stop the loop, and so does a reply with the done line.
    let wait: number | null = null;
    if (out === null) {
      [failures, streak] = [failures + 1, streak + 1];
      note = FAILED + clip(error, noteChars);
      if (streak >= maxFailures) return report("failed", runs, failures, reply, error, now() - start);
    } else {
      [reply, streak] = [out, 0];
      const read = readReply(out, marker);
      if (read.done) return report("done", runs, failures, reply, error, now() - start);
      wait = read.wait;
      note = PREVIOUS + (clip(read.kept, noteChars) || "(no text)");
    }

    // 5. Pick the delay: the reply's WAIT clamped to the bounds when self-paced, else the interval.
    const delay = selfPaced && wait !== null ? Math.min(Math.max(wait, minInterval), maxInterval) : interval;
    if (runs >= maxRuns) break;
    // 6. Stop rather than sleep if the next run would start at or after the time limit.
    if (now() - start + delay >= maxSeconds) return report("max_time", runs, failures, reply, error, now() - start);
    await sleep(delay);
  }
  return report("max_runs", runs, failures, reply, error, now() - start);
}

function readReply(reply: string, marker: string): { done: boolean; wait: number | null; kept: string } {
  // A control line is the whole line, so "I will say LOOP_DONE later" does not stop the loop.
  let [done, wait] = [false, null as number | null];
  const kept: string[] = [];
  for (const line of reply.split("\n")) {
    const bare = trim(line);
    const chars = Array.from(bare);
    const digits = chars.slice(0, 5).join("").toLowerCase() === "wait " ? chars.slice(5).join("") : "";
    if (bare === marker) {
      done = true;
    } else if (/^[0-9]{1,7}$/.test(digits)) {
      wait = Number(digits); // strict: "WAIT 5m" or "WAIT soon" is ordinary text; the last good line decides
    } else {
      kept.push(line);
    }
  }
  return { done, wait, kept: kept.join("\n").trim() };
}

function trim(text: string): string {
  let [a, b] = [0, text.length]; // TRIM is ASCII, so UTF-16 indexes are safe here
  while (a < b && TRIM.includes(text[a])) a++;
  while (b > a && TRIM.includes(text[b - 1])) b--;
  return text.slice(a, b);
}

function clip(text: string, limit: number): string {
  const chars = Array.from(text); // code points, not UTF-16 units
  if (chars.length <= limit) return text;
  return chars.slice(0, limit).join("") + `\n[... ${chars.length - limit} more characters not shown]`;
}

function report(status: string, runs: number, failures: number, reply: string, error: string, elapsed: number) {
  return { status, runs, failures, reply, error, elapsed };
}
