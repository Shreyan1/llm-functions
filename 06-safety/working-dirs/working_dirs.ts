// working_dirs - keep the folders an agent may work in, and check each path a file tool wants against them.
//
//   let state = startDirs("/home/me/app", { home: "/home/me" });   // the project root; home is for ~ and safety
//   state = addDir(state, "../shared-lib").state;                    // /add-dir; changeDir and removeDir likewise
//   const verdict = checkPath(state, "src/main.py");                 // before any file tool runs
//   const text = verdict.allowed ? readFileSync(verdict.path, "utf8") : verdict.reason;
//
// state is {dirs: [root, added...], cwd, home}. Throws Error; checkPath does not.
// Independent reference code. Not the source of any product.

import { lstatSync, realpathSync, statSync } from "node:fs";

export type State = { dirs: string[]; cwd: string; home: string };
export type Change = { state: State; note: string };
export type Verdict = { allowed: boolean; path: string; folder: string; reason: string };

const MAX_PATH_CHARS = 4096; // a path is model text, so it is capped
const MAX_QUOTE_CHARS = 200; // model text quoted back in a message is cut to this
const ERRORS = { // every error text; each {} is filled in order
  root: "the project root must be an absolute path.",
  home: "home must be an absolute path, or empty when there is none.",
  state: "state must be the object that start_dirs returned.",
  max_dirs: "max_dirs must be 1 or more.",
  empty: "the path is empty.",
  text: "the path has a NUL character or is longer than {} characters.",
  no_home: "{} starts with ~, but no home folder was given.",
  tilde_user: "{} starts with ~ but not ~/, and only your own home folder can be written as ~.",
  unresolved: "{} cannot be resolved, because {} is a broken link, a link loop or a folder that cannot be read.",
  not_found: "{} does not exist.",
  not_dir: "{} is a file, not a folder.",
  broad: "{} is the whole disk or holds the home folder, so it would open almost every file to the agent. " +
    "Add a narrower folder, or pass allow_broad to add it anyway.",
  too_many: "there are already {} working folders, the most allowed. Remove one first.",
  remove_root: "{} is the project root, which cannot be removed.",
  not_added: "{} is not an added working folder. {}",
  outside: "{} is outside the working folders, because it resolves to {}. The working folders are {}.",
} as const;

export function startDirs(root: string, { home = "", allowBroad = false } = {}): State {
  // 1. Resolve the project root and the home folder once. The root is always the first folder.
  if (typeof root !== "string" || !root.startsWith("/")) throw fail("root");
  if (typeof home !== "string" || (home && !home.startsWith("/"))) throw fail("home");
  const realHome = home ? resolve("/", "", home)[0] : "";
  const real = folder({ dirs: [], cwd: "/", home: realHome }, root, allowBroad);
  return { dirs: [real], cwd: real, home: realHome };
}

export function addDir(state: State, path: string, { allowBroad = false, maxDirs = 8 } = {}): Change {
  // 4. Add a folder: nothing changes if a folder already holds it; added folders inside it are dropped.
  checkState(state);
  if (maxDirs < 1) throw fail("max_dirs");
  const real = folder(state, path, allowBroad);
  const dirs = state.dirs;
  const holder = holderOf(dirs, real);
  if (holder) {
    const where = holder === real ? "a working folder" : "inside the working folder " + holder;
    return { state: { ...state, dirs: [...dirs] }, note: real + " is already " + where + ", so nothing changed." };
  }
  const dropped = dirs.slice(1).filter((d) => inside(d, real));
  const kept = dirs.filter((d) => !dropped.includes(d));
  if (kept.length >= maxDirs) throw fail("too_many", kept.length);
  const note = "Added " + real + "." + (dropped.length ? " It holds " + dropped.join(", ") +
    ", so they were taken off the list." : "");
  return { state: { ...state, dirs: [...kept, real] }, note };
}

export function removeDir(state: State, path: string): Change {
  // 5. Remove an added folder. If the current folder was inside it, go back to the project root.
  checkState(state);
  const real = resolve(state.cwd, state.home, path)[0];
  const dirs = state.dirs;
  if (real === dirs[0]) throw fail("remove_root", quote(path));
  if (!dirs.slice(1).includes(real)) {
    const added = dirs.length > 1 ? "The added folders are " + dirs.slice(1).join(", ") + "."
      : "No folders were added.";
    throw fail("not_added", quote(path), added);
  }
  const kept = dirs.filter((d) => d !== real);
  let cwd = state.cwd;
  let note = "Removed " + real + ".";
  if (!holderOf(kept, cwd)) {
    cwd = kept[0];
    note += " The current folder was inside it, so it is now the project root " + cwd + ".";
  }
  return { state: { ...state, dirs: kept, cwd }, note };
}

export function changeDir(state: State, path: string): Change {
  // 6. Move the current folder. It must be a folder inside one of the working folders.
  checkState(state);
  const real = folder(state, path, true);
  if (!holderOf(state.dirs, real)) throw fail("outside", quote(path), real, state.dirs.join(", "));
  return { state: { ...state, dirs: [...state.dirs], cwd: real }, note: "The current folder is now " + real + "." };
}

export function checkPath(state: State, path: string): Verdict {
  // 7. The check before a file tool runs. A refusal is an answer with a reason for the model, not an error.
  checkState(state);
  let real: string;
  try {
    real = resolve(state.cwd, state.home, path)[0];
  } catch (e) {
    return { allowed: false, path: "", folder: "", reason: e instanceof Error ? e.message : String(e) };
  }
  const holder = holderOf(state.dirs, real);
  if (holder) return { allowed: true, path: real, folder: holder, reason: "" };
  const reason = fail("outside", quote(path), real, state.dirs.join(", ")).message;
  return { allowed: false, path: real, folder: "", reason };
}

export function describeDirs(state: State): { root: string; writable: string[]; cwd: string; prompt: string } {
  // 8. The list in the shapes other functions take, and one paragraph for the system prompt.
  checkState(state);
  const dirs = state.dirs;
  let names = dirs[0] + " (the project root)" + dirs.slice(1, -1).map((d) => ", " + d).join("");
  names += dirs.length > 1 ? " and " + dirs[dirs.length - 1] : "";
  const prompt = "You may read and change files only inside these working folders, " + names + ". Relative paths " +
    "start from the current folder, " + state.cwd + ". A path outside these folders is refused, so " +
    "if the task needs one, ask the user to add it.";
  return { root: dirs[0], writable: [...dirs], cwd: state.cwd, prompt };
}

function resolve(cwd: string, home: string, path: string): [string, boolean] {
  // 2. Expand ~, join a relative path to cwd and remove . and .. from the text. Then follow links in the
  //    longest part that exists and keep the rest as written: a file about to be created does not exist yet.
  //    Returns [the real path, whether part of it is missing].
  if (!path) throw fail("empty");
  if (path.includes("\0") || Array.from(path).length > MAX_PATH_CHARS) throw fail("text", MAX_PATH_CHARS);
  let text = path;
  if (path === "~" || path.startsWith("~/")) {
    if (!home) throw fail("no_home", quote(path));
    text = home + path.slice(1);
  } else if (path.startsWith("~")) {
    throw fail("tilde_user", quote(path));
  }
  let parts: string[] = [];
  for (const part of (text.startsWith("/") ? text : cwd + "/" + text).split("/")) {
    if (part === "..") parts = parts.slice(0, -1);
    else if (part !== "" && part !== ".") parts.push(part);
  }
  for (let i = parts.length; i > 0; i--) {
    const head = "/" + parts.slice(0, i).join("/");
    let real: string;
    try {
      real = realpathSync(head);
    } catch {
      // it is there but cannot be followed, so where it leads is unknown
      if (lexists(head)) throw fail("unresolved", quote(path), head);
      continue;
    }
    return [(real.replace(/\/+$/, "") + parts.slice(i).map((p) => "/" + p).join("")) || "/", i < parts.length];
  }
  return ["/" + parts.join("/"), parts.length > 0];
}

function lexists(path: string): boolean {
  try {
    lstatSync(path);
    return true;
  } catch {
    return false; // missing, or a file used as a folder on the way
  }
}

function folder(state: State, path: string, allowBroad: boolean): string {
  // 3. A folder to work in: it exists, it is a folder, and it is not / or a folder that holds home.
  const [real, missing] = resolve(state.cwd, state.home, path);
  if (missing) throw fail("not_found", quote(path));
  if (!isDir(real)) throw fail("not_dir", quote(path));
  if (!allowBroad && (real === "/" || (state.home && inside(state.home, real)))) throw fail("broad", real);
  return real;
}

function isDir(path: string): boolean {
  return statSync(path, { throwIfNoEntry: false })?.isDirectory() === true; // false if it is gone since
}

function checkState(state: unknown): void {
  const s = state as Partial<State> | null;
  const dirs = s && typeof s === "object" ? s.dirs : undefined;
  const ok = Array.isArray(dirs) && dirs.length > 0 && dirs.every((d) => typeof d === "string" && d.startsWith("/")) &&
    typeof s?.cwd === "string" && s.cwd.startsWith("/") && typeof s?.home === "string";
  if (!ok) throw fail("state");
}

function holderOf(dirs: string[], real: string): string {
  // The first folder that holds real, or "".
  return dirs.find((d) => inside(real, d)) ?? "";
}

function inside(path: string, folder: string): boolean {
  return path === folder || path.startsWith(folder.replace(/\/+$/, "") + "/");
}

function quote(text: string): string {
  // Model text as a JSON string, cut short so a message cannot flood the context.
  const chars = Array.from(text);
  return JSON.stringify(chars.length <= MAX_QUOTE_CHARS ? text : chars.slice(0, MAX_QUOTE_CHARS).join("") + "...");
}

function fail(key: keyof typeof ERRORS, ...values: (string | number)[]): Error {
  const parts = ERRORS[key].split("{}"); // filled in order, so braces in paths stay as they are
  return new Error("working_dirs: " + parts[0] + values.map((value, i) => String(value) + parts[i + 1]).join(""));
}
