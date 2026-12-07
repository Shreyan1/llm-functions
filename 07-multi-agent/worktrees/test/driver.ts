// Test driver: reads a scenario input on stdin, runs its steps against a real git repository, prints the results.
//
// Input: {"repo": {path: content} or absent, "steps": [...]}. Everything lives in ./case, removed at the end.
// "repo" files are committed as the first commit of case/repo, on branch main. Steps, in order:
//   {"op": "create" | "changes" | "remove", ...arguments}   call the function; record {"result"} or {"error"}
//   {"op": "write", "path", "content"}                     write a file (the "agent's work")
//   {"op": "script", "path", "content"}                    write an executable file (a fake git)
//   {"op": "git", "cwd", "args"}                           run git for setup; a failure stops the case
//   {"op": "list", "cwd"}                                  record the repository's worktrees and branches

import { spawnSync } from "node:child_process";
import { chmodSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";
import { isDeepStrictEqual } from "node:util";
import { createWorktree, removeWorktree, worktreeChanges } from "../worktrees.ts";

type Step = {
  op: string; repo: string; root: string; name: string; path: string; base: string; content: string; cwd: string;
  args: string[]; git?: string; timeout?: number; allow_dirty?: boolean; max_files?: number; force?: boolean;
};
type Input = { repo?: Record<string, string>; steps: Step[] };

// Fixed names and dates make commit ids the same on every run; no user or system git config is read.
Object.assign(process.env, {
  GIT_CONFIG_GLOBAL: "/dev/null", GIT_CONFIG_NOSYSTEM: "1", LC_ALL: "C", GIT_CEILING_DIRECTORIES: process.cwd(),
  GIT_AUTHOR_NAME: "Test", GIT_AUTHOR_EMAIL: "test@example.com", GIT_AUTHOR_DATE: "2026-01-01T00:00:00Z",
  GIT_COMMITTER_NAME: "Test", GIT_COMMITTER_EMAIL: "test@example.com", GIT_COMMITTER_DATE: "2026-01-01T00:00:00Z",
});

function git(cwd: string, args: string[]): string {
  const r = spawnSync("git", args, { cwd, encoding: "utf8", timeout: 30000 });
  if (r.status !== 0) throw new Error("driver: git " + args.join(" ") + " failed: " + (r.stderr ?? "").trim());
  return r.stdout;
}

function write(path: string, content: string, mode: number): void {
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, content);
  chmodSync(path, mode);
}

function call(a: Step): unknown {
  const options = { git: a.git ?? "git", timeout: a.timeout ?? 30 };
  if (a.op === "create") {
    const base = a.base ?? "HEAD";
    return createWorktree(a.repo, a.root, a.name, { ...options, base, allowDirty: a.allow_dirty ?? false });
  }
  if (a.op === "changes") return worktreeChanges(a.path, a.base, { ...options, maxFiles: a.max_files ?? 50 });
  return removeWorktree(a.repo, a.path, { ...options, force: a.force ?? false });
}

function run(args: Input): unknown {
  if (args.repo) {
    for (const [name, content] of Object.entries(args.repo)) write("case/repo/" + name, content, 0o644);
    git("case/repo", ["init", "-q", "-b", "main"]);
    git("case/repo", ["add", "-A"]);
    git("case/repo", ["commit", "-q", "-m", "first"]);
  }
  const steps: unknown[] = [];
  for (const step of args.steps) {
    if (step.op === "write" || step.op === "script") {
      write(step.path, step.content, step.op === "script" ? 0o755 : 0o644);
    } else if (step.op === "git") {
      git(step.cwd, step.args);
    } else if (step.op === "list") {
      const trees = git(step.cwd, ["worktree", "list", "--porcelain"]).split("\n")
        .filter((line) => line.startsWith("worktree ")).map((line) => line.slice(9));
      const branches = git(step.cwd, ["branch", "--format=%(refname:short)"]).split(/\s+/).filter((b) => b);
      steps.push({ worktrees: trees, branches });
    } else {
      try {
        steps.push({ result: call(step) });
      } catch (e) {
        steps.push({ error: e instanceof Error ? e.message : String(e) });
      }
    }
  }
  return { steps };
}

const args = JSON.parse(readFileSync(0, "utf8"));
mkdirSync("case"); // fails, so nothing is removed, if a case folder is already there
const before = structuredClone(args);
let out: unknown;
try {
  const result = run(args);
  out = isDeepStrictEqual(args, before) ? { result } : { error: "driver: the function changed its input" };
} catch (e) {
  out = { error: e instanceof Error ? e.message : String(e) };
} finally {
  rmSync("case", { recursive: true, force: true });
}
console.log(JSON.stringify(out));
