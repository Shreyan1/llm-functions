// instruction_files - find the project instruction files an agent should load and merge them into one text.
//
//   const found = instructionFiles("/home/me/repo/api", "/home/me/repo");   // AGENTS.md from repo down to repo/api
//   const found = instructionFiles(cwd, root, { names: ["CLAUDE.md", "AGENTS.md"], userFiles: [userClaudeMd] });
//   systemPrompt += "\n\n" + found.text;
//
// Returns { text, files: [{ path, text }], skipped: [{ path, reason }] }: merged text and a report.
// Independent reference code. Not the source of any product.

import { existsSync, readFileSync, realpathSync, statSync } from "node:fs";
import { dirname, join, relative, resolve, sep } from "node:path";

type Options = {
  names?: readonly string[];
  userFiles?: readonly string[];
  allow?: readonly string[];
  maxBytes?: number;
  maxDepth?: number;
};
type Skipped = { path: string; reason: string };
type Instruction = { path: string; text: string };
type Result = { text: string; files: Instruction[]; skipped: Skipped[] };
type State = {
  root: string; allowed: string[]; left: number; maxDepth: number;
  seen: Set<string>; files: Instruction[]; skipped: Skipped[];
};

export function instructionFiles(cwd: string, root: string, options: Options = {}): Result {
  const names = options.names ?? ["AGENTS.md"];
  const maxBytes = options.maxBytes ?? 16384;
  const maxDepth = options.maxDepth ?? 4;
  // 1. Check the arguments, since each of these would silently load nothing.
  if (names.length === 0 || names.some((name) => name === "")) {
    throw new Error("instruction_files: names must list at least one file name");
  }
  if (maxBytes < 1) throw new Error("instruction_files: max_bytes must be 1 or more");
  if (maxDepth < 0) throw new Error("instruction_files: max_depth must be 0 or more");
  for (const [what, path] of [["root", root], ["cwd", cwd]]) {
    if (!isFolder(path)) throw new Error("instruction_files: " + what + " is not a folder: " + path);
  }
  const realRoot = realpathSync(root);
  const realCwd = realpathSync(cwd);
  if (!inside(realCwd, realRoot)) throw new Error("instruction_files: cwd is not inside root");

  // 2. List the candidates: the user files first, then each folder from root down to cwd.
  const folders = [realRoot];
  const rel = relative(realRoot, realCwd);
  for (const part of rel === "" ? [] : rel.split(sep)) {
    folders.push(join(folders[folders.length - 1], part));
  }
  const groups = [[...(options.userFiles ?? [])], ...folders.map((folder) => names.map((name) => join(folder, name)))];

  // 3. In each group the first usable file wins; any other file there is reported as shadowed.
  const st: State = {
    root: realRoot, allowed: [realRoot, ...(options.allow ?? []).map(realPath)], left: maxBytes, maxDepth,
    seen: new Set(), files: [], skipped: [],
  };
  for (const [n, group] of groups.entries()) {
    let used = "";
    for (const path of group) {
      if (!existsSync(path)) continue; // most folders have no instruction file
      // the same file through a link, such as CLAUDE.md linked to AGENTS.md
      if (used && st.seen.has(realPath(path))) continue;
      if (used) {
        st.skipped.push({ path: label(st, realPath(path)), reason: "shadowed by " + used });
      } else if (loadTree(st, path, n === 0)) {
        used = label(st, realPath(path));
      }
    }
  }
  const text = st.files.map((f) => "Instructions from " + f.path + ":\n\n" + f.text).join("\n\n");
  return { text, files: st.files, skipped: st.skipped };
}

function loadTree(st: State, top: string, trusted: boolean): boolean {
  // 4. Load one file, then the files it includes, depth first. Returns whether the top file counts as used.
  const queue: [string, number][] = [[top, 0]];
  let i = 0;
  while (i < queue.length) { // each include is a line of a loaded file, and loaded bytes are capped
    const [path, depth] = queue[i];
    i += 1;
    const real = realPath(path);
    const name = label(st, real);
    const [text, size, why] = loadFile(st, real, depth, trusted && depth === 0);
    if (why) {
      st.skipped.push({ path: name, reason: why });
      if (depth === 0) return why === "already included"; // its text is in already, so the folder is covered
      continue;
    }
    st.seen.add(real);
    st.files.push({ path: name, text: strip(text) });
    st.left -= size;
    if (trusted && depth === 0) st.allowed.push(dirname(real)); // the user's own file may include its neighbours
    // 5. Includes go straight after the file that names them, so the merged text keeps their order.
    const folder = dirname(real);
    queue.splice(i, 0, ...includes(text).map((p): [string, number] => [resolve(folder, p), depth + 1]));
  }
  return true;
}

function loadFile(st: State, real: string, depth: number, trusted: boolean): [string, number, string] {
  // Returns [text, size in bytes, ""] or ["", 0, the reason it was skipped].
  if (!existsSync(real)) return ["", 0, "not found"];
  if (!trusted && !st.allowed.some((folder) => inside(real, folder))) return ["", 0, "outside the allowed folders"];
  if (st.seen.has(real)) return ["", 0, "already included"]; // a cycle, or a file reached twice
  if (depth > st.maxDepth) return ["", 0, "include depth over the limit"];
  if (!statSync(real).isFile()) return ["", 0, "not a file"];
  // checked before reading, so a huge file is never read
  if (statSync(real).size > st.left) return ["", 0, "over the size limit"];
  let data: Buffer;
  try {
    data = readFileSync(real);
  } catch {
    return ["", 0, "cannot be read"];
  }
  let text: string;
  try {
    text = new TextDecoder("utf-8", { fatal: true }).decode(data); // removes a leading BOM, as some editors write
  } catch {
    return ["", 0, "not UTF-8 text"];
  }
  if (!strip(text)) return ["", 0, "empty"];
  return [text, data.length, ""];
}

function includes(text: string): string[] {
  // Paths from lines that hold only @path, outside fenced code blocks.
  const found: string[] = [];
  let fenced = false;
  for (const raw of text.split("\n")) {
    const line = strip(raw);
    if (line.startsWith("```") || line.startsWith("~~~")) {
      fenced = !fenced;
    } else if (!fenced && line.length > 1 && line[0] === "@" && !line.includes(" ") && !line.includes("\t")) {
      found.push(line.slice(1));
    }
  }
  return found;
}

function realPath(path: string): string {
  // Links resolved for a file that exists; a missing one is only tidied, so it can still be named.
  return existsSync(path) ? realpathSync(path) : resolve(path);
}

function label(st: State, real: string): string {
  return inside(real, st.root) ? relative(st.root, real) : real;
}

function inside(path: string, folder: string): boolean {
  return path === folder || path.startsWith(folder.endsWith(sep) ? folder : folder + sep);
}

function isFolder(path: string): boolean {
  return existsSync(path) && statSync(path).isDirectory();
}

function strip(text: string): string {
  return text.replace(/^[ \t\r\n]+|[ \t\r\n]+$/g, ""); // same characters as the other two languages
}
