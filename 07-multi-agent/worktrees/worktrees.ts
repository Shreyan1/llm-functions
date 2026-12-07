// worktrees - give each piece of agent work its own git worktree, report what changed in it, and remove it safely.
//
//   const wt = createWorktree("/my/repo", ".worktrees", "Fix the login bug");  // {path, branch, base}
//   const report = worktreeChanges(wt.path, wt.base);                          // {text, files, uncommitted, ...}
//   const out = removeWorktree("/my/repo", wt.path);                           // {removed: false, text: "Not..."}
//
// Runs git as a subprocess, never through a shell, with a timeout and capped output. Throws Error.
// Independent reference code. Not the source of any product.

import { spawnSync } from "node:child_process";
import { lstatSync, realpathSync, statSync } from "node:fs";
import { isAbsolute } from "node:path";

export type Created = { path: string; branch: string; base: string };
export type FileChange = { status: string; path: string };
export type Changes = {
  branch: string; commits: number; files: FileChange[]; files_total: number; diff_stat: string;
  uncommitted: boolean; text: string;
};
export type Removed = { removed: boolean; text: string };
type GitOptions = { git?: string; timeout?: number };

const BRANCH_PREFIX = "worktree-";
const MAX_NAME = 40; // characters in a generated folder name
const NO_GIT = "Install git, or pass the path to it.";
const MAX_OUTPUT = 1000000; // bytes kept from one git command; more is an error, not a silent cut

export function createWorktree(repo: string, root: string, name: string,
  options: GitOptions & { base?: string; allowDirty?: boolean } = {}): Created {
  const { base = "HEAD", allowDirty = false, git = "git", timeout = 30 } = options;
  const fn = "create_worktree";
  // 1. Check the arguments, find the repository, and make a safe name: letters, digits, single hyphens.
  const top = openRepo(fn, git, repo, base, timeout);
  const slug = safeName(name);
  if (!slug) throw new Error(fn + ': the name needs at least one letter or digit, such as "fix-login".');
  if (typeof root !== "string" || root.replace(/^\/+|\/+$/g, "") === "") {
    throw new Error(fn + ': root must name a folder, such as ".worktrees".');
  }

  // 2. Find the commit to start from.
  const commit = resolve(fn, git, top, base, timeout);

  // 3. Refuse a dirty checkout: the worktree starts from a commit, so uncommitted edits would be missing.
  if (!allowDirty) {
    const dirty = statusEntries(fn, git, top, timeout, ["--untracked-files=no"]);
    if (dirty.length > 0) {
      throw new Error(fn + ": " + top + " has uncommitted changes (" + plural(dirty.length, "file") + ", such as " +
        dirty[0].slice(3) + "), which the new worktree would not have. Commit or stash them, or pass allow_dirty " +
        "to start from the last commit.");
    }
  }

  // 4. Refuse a branch or folder that already exists, rather than reuse other work.
  const branch = BRANCH_PREFIX + slug;
  const [code] = runGit(fn, git, top, ["show-ref", "--verify", "--quiet", "refs/heads/" + branch], timeout);
  if (code === 0) {
    throw new Error(fn + ": branch " + branch + " already exists. Pick another name, or remove the old worktree " +
      "first.");
  }
  const folder = isAbsolute(root) ? root.replace(/\/+$/, "") : top + "/" + root.replace(/\/+$/, "");
  const path = folder + "/" + slug;
  if (lstatSync(path, { throwIfNoEntry: false }) !== undefined) {
    throw new Error(fn + ": " + path + " already exists. Pick another name or root.");
  }

  // 5. Create it: a new branch at the base commit, checked out in its own folder.
  gitOk(fn, git, top, ["worktree", "add", "--quiet", "-b", branch, path, commit], timeout);
  return { path: realpathSync(path), branch, base: commit };
}

export function worktreeChanges(path: string, base: string, options: GitOptions & { maxFiles?: number } = {}): Changes {
  const { git = "git", timeout = 30, maxFiles = 50 } = options;
  const fn = "worktree_changes";
  if (!Number.isInteger(maxFiles) || maxFiles < 1) throw new Error(fn + ": max_files must be at least 1.");
  // 1. Find the worktree, its branch and the base commit.
  const top = openRepo(fn, git, path, base, timeout);
  const branch = gitOk(fn, git, top, ["branch", "--show-current"], timeout).trim();
  const commit = resolve(fn, git, top, base, timeout);

  // 2. Count new commits, and list every file that differs from the base: committed, staged or not.
  const commits = count(fn, gitOk(fn, git, top, ["rev-list", "--count", commit + "..HEAD"], timeout));
  const fields = gitOk(fn, git, top, ["diff", "--name-status", "--no-renames", "-z", commit], timeout).split("\0");
  const files: FileChange[] = [];
  for (let i = 0; i < fields.length - 1; i += 2) files.push({ status: fields[i], path: fields[i + 1] });
  const stat = gitOk(fn, git, top, ["diff", "--shortstat", commit], timeout).trim();

  // 3. Add untracked files, which git diff does not show. A new folder counts as one entry.
  const status = statusEntries(fn, git, top, timeout, []);
  for (const e of status) if (e.startsWith("??")) files.push({ status: "?", path: e.slice(3) });

  // 4. Write the short report, listing at most max_files files.
  const head = branch ? "Branch " + branch : "Detached HEAD";
  const lines = [head + ": " + plural(commits, "commit") + " since " + commit.slice(0, 12) + ", " +
    (status.length > 0 ? "with uncommitted changes" : "nothing uncommitted") + ".", stat || "No tracked file changed."];
  const shown = files.slice(0, maxFiles);
  for (const f of shown) lines.push(f.status + " " + f.path);
  if (files.length > maxFiles) lines.push("[... " + (files.length - maxFiles) + " more not listed]");
  return { branch, commits, files: shown, files_total: files.length, diff_stat: stat, uncommitted: status.length > 0,
    text: lines.join("\n") };
}

export function removeWorktree(repo: string, path: string, options: GitOptions & { force?: boolean } = {}): Removed {
  const { force = false, git = "git", timeout = 30 } = options;
  const fn = "remove_worktree";
  // 1. Find the worktree in the repository's list. The main checkout is never removed.
  const top = openRepo(fn, git, repo, "HEAD", timeout);
  if (!statSync(path, { throwIfNoEntry: false })?.isDirectory()) {
    throw new Error(fn + ": " + path + " is not a folder. If it was deleted by hand, run git worktree prune.");
  }
  const target = realpathSync(path);
  const [head, branch] = findWorktree(fn, git, top, path, target, timeout);

  // 2. Look for work that removing it would lose: uncommitted files, and commits no other branch has.
  const dirty = statusEntries(fn, git, target, timeout, []);
  const others = ["--not", ...(branch ? ["--exclude=" + branch] : []), "--branches", "--remotes"];
  const unmerged = count(fn, gitOk(fn, git, top, ["rev-list", "--count", head, ...others], timeout));
  const lost: string[] = [];
  if (dirty.length > 0) lost.push(plural(dirty.length, "uncommitted file") + " (such as " + dirty[0].slice(3) + ")");
  if (unmerged > 0) lost.push(plural(unmerged, "commit") + " that no other branch has");

  // 3. Refuse unless forced, and say why.
  if (lost.length > 0 && !force) {
    return { removed: false, text: "Not removed: " + path + " has " + lost.join(" and ") + ". Commit and merge " +
      "that work, or call again with force to delete it." };
  }

  // 4. Remove the folder, then its branch. -D, because step 2 already did git's own merged check, and wider.
  gitOk(fn, git, top, ["worktree", "remove", force ? "--force" : "--", target], timeout);
  let text = "Removed " + path;
  if (branch) {
    gitOk(fn, git, top, ["branch", "-D", branch], timeout);
    text += " and branch " + branch;
  }
  if (lost.length > 0) text += ", deleting " + lost.join(" and ");
  if (unmerged > 0) text += ". Its last commit was " + head.slice(0, 12); // how to find the work again
  return { removed: true, text: text + "." };
}

function findWorktree(fn: string, git: string, top: string, path: string, target: string,
  timeout: number): [string, string] {
  // The linked worktree at target, from the repository's own list: [HEAD commit, branch or ""].
  const records = gitOk(fn, git, top, ["worktree", "list", "--porcelain", "-z"], timeout).split("\0\0");
  for (const [i, record] of records.entries()) {
    const fields = record.split("\0");
    if (fields[0] !== "worktree " + target) continue;
    if (i === 0) throw new Error(fn + ": " + path + " is the main checkout, not a worktree you can remove.");
    const head = fields.find((f) => f.startsWith("HEAD "))?.slice(5) ?? "";
    return [head, fields.find((f) => f.startsWith("branch refs/heads/"))?.slice(18) ?? ""];
  }
  throw new Error(fn + ": " + path + " is not a worktree of " + top + ".");
}

function openRepo(fn: string, git: string, folder: string, ref: string, timeout: number): string {
  // The repository's top folder, after the checks every function shares.
  if (!Number.isInteger(timeout) || timeout < 1) {
    throw new Error(fn + ": timeout must be a whole number of seconds, at least 1.");
  }
  if (typeof folder !== "string" || !statSync(folder, { throwIfNoEntry: false })?.isDirectory()) {
    throw new Error(fn + ": " + folder + " is not a folder.");
  }
  if (typeof ref !== "string" || ref.trim() === "" || ref.startsWith("-")) { // "-x" would be read as an option
    throw new Error(fn + ': "' + ref + '" is not a valid base.');
  }
  const [code, out] = runGit(fn, git, folder, ["rev-parse", "--show-toplevel"], timeout);
  if (code !== 0) throw new Error(fn + ": " + folder + " is not inside a git repository.");
  return out.trim();
}

function safeName(name: string): string {
  // ASCII letters and digits kept (lower-cased), every other run of characters made one hyphen.
  if (typeof name !== "string") return "";
  let out = "";
  for (const ch of name) {
    if (out.length > MAX_NAME) break; // a model may send a whole paragraph as the name
    if ((ch >= "a" && ch <= "z") || (ch >= "0" && ch <= "9")) out += ch;
    else if (ch >= "A" && ch <= "Z") out += ch.toLowerCase();
    else if (out && !out.endsWith("-")) out += "-";
  }
  return out.slice(0, MAX_NAME).replace(/^-+|-+$/g, "");
}

function plural(n: number, word: string): string {
  return n + " " + word + (n === 1 ? "" : "s");
}

function count(fn: string, text: string): number {
  if (!/^\d+$/.test(text.trim())) throw new Error(fn + ": git rev-list did not print a count.");
  return Number(text.trim());
}

function resolve(fn: string, git: string, top: string, base: string, timeout: number): string {
  const [code, out] = runGit(fn, git, top, ["rev-parse", "--verify", "--quiet", base + "^{commit}"], timeout);
  if (code !== 0) {
    throw new Error(fn + ': "' + base + '" does not name a commit in ' + top +
      ". A new repository needs one commit first.");
  }
  return out.trim();
}

function statusEntries(fn: string, git: string, folder: string, timeout: number, extra: string[]): string[] {
  // One "XY path" entry per changed file, untracked included unless extra says otherwise.
  const out = gitOk(fn, git, folder, ["status", "--porcelain", "-z", "--no-renames", ...extra], timeout);
  return out.split("\0").filter((e) => e !== "");
}

function gitOk(fn: string, git: string, cwd: string, args: string[], timeout: number): string {
  const [code, out, err] = runGit(fn, git, cwd, args, timeout);
  if (code !== 0) {
    throw new Error(fn + ": git " + args[0] + " failed: " + Array.from(err.trim()).slice(0, 300).join(""));
  }
  return out;
}

function runGit(fn: string, git: string, cwd: string, args: string[], timeout: number): [number, string, string] {
  // [exit code, stdout, stderr]. No shell, no input, a time limit, and at most MAX_OUTPUT bytes kept.
  const r = spawnSync(git, args, { cwd, stdio: ["ignore", "pipe", "pipe"], timeout: timeout * 1000,
    maxBuffer: MAX_OUTPUT, killSignal: "SIGKILL" });
  const code = (r.error as NodeJS.ErrnoException | undefined)?.code;
  if (code === "ENOENT") throw new Error(fn + ": git was not found (tried " + git + "). " + NO_GIT);
  if (code === "ETIMEDOUT") {
    throw new Error(fn + ": git " + args[0] + " did not finish within the " + timeout +
      "-second timeout, so it was stopped.");
  }
  if (code === "ENOBUFS") throw new Error(fn + ": git " + args[0] + " printed more than " + MAX_OUTPUT + " bytes.");
  if (r.error) throw new Error(fn + ": could not run " + git + ". Check that it is a program you may run.");
  const decoder = new TextDecoder(); // replaces bad bytes the way Python and Rust do
  return [r.status ?? -1, decoder.decode(r.stdout), decoder.decode(r.stderr)];
}
