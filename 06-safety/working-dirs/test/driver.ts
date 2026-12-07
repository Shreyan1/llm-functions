// Test driver: reads a scenario input on stdin, runs its steps against one working-folder state, prints the results.
//
// Input: {steps: [...]}. Each step is one call; its result, or {error}, is recorded, and the state carries on:
//   {op: "start", root, home?, allow_broad?}
//   {op: "add", path, allow_broad?, max_dirs?}      {op: "remove", path}      {op: "cd", path}
//   {op: "check", path}                              {op: "describe"}
// A step may carry its own "state", used instead of the one carried on (to test a broken state).

import { readFileSync } from "node:fs";
import { isDeepStrictEqual } from "node:util";
import { addDir, changeDir, checkPath, describeDirs, removeDir, startDirs } from "../working_dirs.ts";
import type { State } from "../working_dirs.ts";

type Step = { op: string; path: string; root: string; home?: string; allow_broad?: boolean; max_dirs?: number;
  state?: State };

function call(step: Step, given: State | null): unknown {
  const state = given as State; // a missing state is for the function to refuse
  if (step.op === "start") return startDirs(step.root, { home: step.home, allowBroad: step.allow_broad });
  if (step.op === "add") return addDir(state, step.path, { allowBroad: step.allow_broad, maxDirs: step.max_dirs });
  if (step.op === "remove") return removeDir(state, step.path);
  if (step.op === "cd") return changeDir(state, step.path);
  if (step.op === "check") return checkPath(state, step.path);
  return describeDirs(state);
}

function run(args: { steps: Step[] }): unknown[] {
  let state: State | null = null;
  const results: unknown[] = [];
  for (const step of args.steps) {
    const use = "state" in step ? (step.state ?? null) : state;
    const before = structuredClone(use);
    let out: unknown;
    try {
      out = call(step, use);
    } catch (e) {
      results.push({ error: e instanceof Error ? e.message : String(e) });
      continue;
    }
    if (!isDeepStrictEqual(use, before)) throw new Error("driver: the function changed its input");
    results.push(out);
    const next = out as { state?: State };
    state = step.op === "start" ? (out as State) : (next.state ?? state);
  }
  return results;
}

try {
  console.log(JSON.stringify({ result: run(JSON.parse(readFileSync(0, "utf8"))) }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
