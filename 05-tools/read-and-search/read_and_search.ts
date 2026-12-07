// read_and_search - the read-only file tools for a model: read a file, search file contents, find files by name.
//
//   const reply = await llm(messages, readAndSearchTools());          // the three definitions the model reads
//   const call = reply.message.tool_calls[0].function;
//   const text = readAndSearch(call.name, call.arguments, { root: "/my/project" });
//
// name and arguments come from the tool call. Returns a text for the model. Throws an Error whose text is for
// the model too. No model calls. Every path stays inside root.
// Independent reference code. Not the source of any product.

import { existsSync, readdirSync, readFileSync, realpathSync, statSync } from "node:fs";
import { resolve as resolvePath, sep } from "node:path";

type Schema = { type: string; description: string };
type Parameters = { type: "object"; properties: Record<string, Schema>; required: string[] };
type Tool = { type: "function"; function: { name: string; description: string; parameters: Parameters } };
type Atom = { kind: string; repeat: string; negate: boolean; ranges: readonly (readonly [number, number])[] };
type Options = { root?: string; maxLines?: number; maxBytes?: number; maxResults?: number; maxFiles?: number };

export function readAndSearchTools(): Tool[] {
  const prop = (type: string, description: string): Schema => ({ type, description });
  const definitions: [string, string, Record<string, Schema>][] = [
    ["read_file", "Read a text file. Each line starts with its number and | , which are not part of the file. " +
      "A long file comes in parts, and the reply says which start_line to read next.",
    { path: prop("string", "Path of the file, relative to the project folder."),
      start_line: prop("integer", "First line to read, counting from 1. Default 1."),
      end_line: prop("integer", "Last line to read. Default: the end of the file.") }],
    ["search_files", "Search inside files and list each matching line as path:line: text. pattern is a regular " +
      "expression with . * + ? \\d \\w \\s ^ $ and |, but no ( ) or [ ], unless literal is true. A pattern with " +
      "no capital letters ignores case. Skips .git, node_modules and the like.",
    { pattern: prop("string", "What to look for, such as def main or TODO|FIXME."),
      path: prop("string", "File or folder to search in. Default: the whole project."),
      literal: prop("boolean", "Match pattern as plain text. Default false.") }],
    ["find_files", "Find files by name in a folder and all the folders inside it, and list their paths. In " +
      "pattern, * matches any run of characters and ? any one character, such as *.py or test_*.py. " +
      "Case is ignored.",
    { pattern: prop("string", "A file name pattern, such as *.py. Folders go in path."),
      path: prop("string", "Folder to look in. Default: the whole project.") }],
  ];
  return definitions.map(([name, description, properties]) => ({ type: "function", function: { name, description,
    parameters: { type: "object", properties, required: [Object.keys(properties)[0]] } } }));
}

const MAX_LINE_CHARS = 500; // a longer line is minified or generated, and would flood a small context
const MAX_QUOTE_CHARS = 60; // model text quoted back in an error is cut to this
const SKIP_DIRS = [".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", ".tox", "target"] as const;
const CLASSES: Record<string, readonly (readonly [number, number])[]> = { // rule: allow R6 because it is only read
  d: [[48, 57]], w: [[48, 57], [65, 90], [95, 95], [97, 122]], s: [[9, 13], [32, 32]] } as const;
const EXAMPLES: Record<string, string> = { read_file: '{"path": "src/app.py"}', // rule: allow R6 because only read
  search_files: '{"pattern": "def main"}', find_files: '{"pattern": "*.py"}' } as const;
const KINDS: Record<string, string> = { // rule: allow R6 because this table is only read
  string: "text in quotes", boolean: "true or false, without quotes",
  integer: "a line number of 1 or more, without quotes, such as 10" } as const;
const ERRORS = { // every error text; each {} is filled in order
  limits: "max_lines, max_bytes, max_results and max_files must each be 1 or more.",
  no_tool: "there is no tool called {}. The tools are read_file, search_files and find_files.",
  not_json: "the arguments are not a JSON object. Send one such as {}.",
  missing: "{} is missing or empty. Send arguments such as {}.",
  type: "{} must be {}.",
  outside: "{} is outside the project folder. Give a path inside it, relative to the project folder.",
  not_found: "{} does not exist. Use find_files to look for it by name.",
  is_dir: "{} is a folder, not a file. Use find_files with path {} to list its files.",
  binary: "{} is not a text file (it is not UTF-8, or it has zero bytes), so it cannot be shown.",
  order: "end_line {} is before start_line {}.",
  past_end: "start_line {} is past the end of {}, which has {} lines.",
  name_only: "the pattern {} has a /, but it matches file names only. Put the folder in path instead, such as " +
    '{"pattern": "*.py", "path": "src"}.',
  syntax: "the pattern has {}, which is not supported. It may use . * + ? \\d \\w \\s ^ $ and |. " +
    "Put \\ before a character to match it as itself, or set literal to true.",
} as const;

export function readAndSearch(name: string, args: string, options: Options = {}): string {
  const { root = ".", maxLines = 2000, maxBytes = 20000, maxResults = 100, maxFiles = 20000 } = options;
  if (Math.min(maxLines, maxBytes, maxResults, maxFiles) < 1) throw fail("read_and_search", "limits");
  // 1. Know the tool, and check its arguments: names, types and the required one.
  if (!Object.hasOwn(EXAMPLES, name)) throw fail("read_and_search", "no_tool", quote(name));
  const values = parseArguments(name, args);

  // 2. Resolve the path, following links. Refuse a path that is missing or ends up outside root.
  const path = String(values.path ?? ".");
  const [realRoot, rel, full] = resolve(name, root, path);
  if (name === "read_file") return readFile(values, path, full, maxLines, maxBytes);

  // 3. Walk the files in name order and keep each path, or each line, that matches.
  const search = name === "search_files";
  const text = String(values.pattern);
  const pattern = search ? compilePattern(text, values.literal === true) : glob(text);
  const fold = !/[A-Z]/.test(text); // smart case: no capitals, so case is ignored
  const [files, stopped] = walk(realRoot, rel, statSync(full).isDirectory(), maxFiles);
  const rows: string[] = [];
  for (const file of files) {
    if (!search && matches(pattern, file.split("/").pop() ?? "", true)) rows.push(file);
    for (const [n, line] of (search ? readLines(realRoot + sep + file) ?? [] : []).entries()) { // not text: skipped
      const hit = rows.length <= maxResults && matches(pattern, line, fold);
      if (hit) rows.push(file + ":" + (n + 1) + ": " + cut(line));
    }
    if (rows.length > maxResults) break; // one more than is shown, so the reply can say there are more
  }

  // 4. Cut the list to max_results and max_bytes, and say what was left out.
  const shown = fit(rows.slice(0, maxResults), maxBytes);
  const where = path === "." ? "the project" : path;
  const none = (search ? "No matches for " : "No files match ") + quote(text) + " in " + where + ".";
  const out = shown > 0 ? rows.slice(0, shown) : [none];
  const what = search ? "matches" : "files";
  if (shown < rows.length) out.push(`[Showing only the first ${shown} ${what}. Narrow the path or pattern.]`);
  if (stopped) out.push(`[Looked at only ${maxFiles} files and folders, so some ${what} may be missing.]`);
  return out.join("\n");
}

function parseArguments(name: string, text: string): Record<string, unknown> {
  const parameters = readAndSearchTools().filter((t) => t.function.name === name)[0].function.parameters;
  let args: unknown = null; // stays null when the text is not JSON
  try { args = JSON.parse(text.trim() || "{}"); } catch { args = null; } // some servers send "" for an empty object
  if (typeof args !== "object" || args === null || Array.isArray(args)) throw fail(name, "not_json", EXAMPLES[name]);
  const given = args as Record<string, unknown>;
  const values: Record<string, unknown> = {};
  for (const [key, schema] of Object.entries(parameters.properties)) {
    const value = given[key];
    if (value === null || value === undefined || value === "") {
      if (parameters.required.includes(key)) throw fail(name, "missing", key, EXAMPLES[name]);
      continue; // left out: the default is used
    }
    const line = typeof value === "number" && Number.isInteger(value) && value >= 1 && value < 1000000000;
    if ((line ? "integer" : typeof value) !== schema.type) throw fail(name, "type", key, KINDS[schema.type]);
    values[key] = value;
  }
  return values;
}

function resolve(name: string, root: string, path: string): [string, string, string] {
  const realRoot = realpathSync(root);
  const prefix = realRoot.endsWith(sep) ? realRoot : realRoot + sep;
  const joined = resolvePath(realRoot, path);
  const full = existsSync(joined) ? realpathSync(joined) : joined; // a link may lead outside
  if (full !== realRoot && !full.startsWith(prefix)) throw fail(name, "outside", path);
  if (!existsSync(full)) throw fail(name, "not_found", path);
  return [realRoot, full === realRoot ? "" : full.slice(prefix.length).split(sep).join("/"), full];
}

function readFile(values: Record<string, unknown>, path: string, full: string, maxLines: number, maxBytes: number) {
  // Number the lines from start_line, at most max_lines of them and max_bytes in all, and say what is left.
  if (statSync(full).isDirectory()) throw fail("read_file", "is_dir", path, quote(path));
  const lines = readLines(full);
  const start = Number(values.start_line ?? 1);
  const end = values.end_line === undefined ? null : Number(values.end_line);
  if (lines === null) throw fail("read_file", "binary", path);
  if (end !== null && end < start) throw fail("read_file", "order", end, start);
  if (start > lines.length) throw fail("read_file", "past_end", start, path, lines.length);
  const last = end === null ? lines.length : Math.min(end, lines.length);
  const stop = Math.min(last, start + maxLines - 1);
  let rows: string[] = [];
  for (let n = start; n <= stop; n++) rows.push(String(n).padStart(String(stop).length) + "| " + cut(lines[n - 1]));
  rows = rows.slice(0, fit(rows, maxBytes));
  const shown = start + rows.length - 1;
  const more = shown < last ? ` Call read_file with start_line ${shown + 1} to read more.` : "";
  if (start > 1 || shown < lines.length) rows.push(`[Showing lines ${start}-${shown} of ${lines.length}.${more}]`);
  return rows.join("\n");
}

function readLines(full: string): string[] | null {
  // The lines of a UTF-8 text file without their line endings, or null if it is not text.
  const decoder = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }); // keeps a BOM, as Python and Rust do
  let text = "";
  try { text = decoder.decode(readFileSync(full)); } catch { return null; } // not readable, or not UTF-8
  const lines = (text.endsWith("\n") ? text.slice(0, -1) : text).split("\n"); // after the last line ending: no line
  return text.includes("\0") ? null : text === "" ? [] : lines.map((line) => line.replace(/\r$/, ""));
}

function walk(realRoot: string, start: string, isDir: boolean, maxFiles: number): [string[], boolean] {
  // Files under start, depth first in name order. Links are not followed and SKIP_DIRS are not entered.
  const stack: [string, boolean][] = [[start, isDir]];
  const files: string[] = [];
  let added = 0;
  for (let pass = 0; pass <= maxFiles; pass++) { // each pass takes one entry, and at most maxFiles are ever added
    const next = stack.pop();
    if (next === undefined) break;
    const [current, dir] = next;
    if (!dir) { files.push(current); continue; }
    let entries: [string, boolean][] = [];
    try { // a folder that cannot be read is left out
      entries = readdirSync(realRoot + sep + current, { withFileTypes: true })
        .filter((e) => e.isFile() || e.isDirectory()).map((e) => [e.name, e.isDirectory()]);
    } catch { continue; }
    entries.sort((a, b) => Buffer.compare(Buffer.from(b[0]), Buffer.from(a[0]))); // reversed: first name taken first
    for (const [entry, sub] of entries) {
      if (added < maxFiles && !(sub && (SKIP_DIRS as readonly string[]).includes(entry))) {
        added++;
        stack.push([current ? current + "/" + entry : entry, sub]);
      }
    }
  }
  return [files, added === maxFiles];
}

function compilePattern(pattern: string, literal: boolean): Atom[][] {
  // Alternatives, each a list of atoms. Kind "c" reads one character that is in ranges (or not, when negate);
  // "^" and "$" test the position instead. repeat is "", "?", "*" or "+".
  const chars = Array.from(pattern);
  if (literal) return [chars.map((c) => one(c.codePointAt(0) ?? 0))];
  const alternatives: Atom[][] = [];
  let atoms: Atom[] = [];
  let i = 0;
  for (let pass = 0; pass < chars.length && i < chars.length; pass++) { // each pass reads at least one character
    const [c, after, last] = [chars[i], chars[i + 1] ?? "", atoms[atoms.length - 1]];
    i++;
    if (c === "|") { alternatives.push(atoms); atoms = []; continue; }
    if ("*+?".includes(c) && last?.kind === "c" && (last.repeat === "" || c === "?")) {
      last.repeat = last.repeat || c; // a ? after a repeat makes it lazy, which matches the same lines
      continue;
    }
    if ("*+?".includes(c)) throw fail("search_files", "syntax", "a " + c + " that has nothing to repeat");
    if ("()[]".includes(c) || c === "{" && after >= "0" && after <= "9") throw fail("search_files", "syntax", c);
    const unknown = c === "\\" && (after === "" || /^[A-Za-z0-9]$/.test(after) && !(after in CLASSES));
    if (unknown) throw fail("search_files", "syntax", "\\" + after);
    if (c === "\\") i++; // ^ or $, . for any character, \d \w \s, a character after \, or a plain character
    const code = (c === "\\" ? after : c).codePointAt(0) ?? 0;
    const ranges = c === "\\" && after in CLASSES ? CLASSES[after] : "^$.".includes(c) ? [] : one(code).ranges;
    atoms.push({ kind: "^$".includes(c) ? c : "c", repeat: "", negate: c === ".", ranges });
  }
  return [...alternatives, atoms];
}

function glob(pattern: string): Atom[][] {
  // A file name pattern as atoms: * reads any run of characters and ? any one. A leading **/ is dropped,
  // because every folder is looked in anyway.
  const name = pattern.startsWith("**/") ? pattern.slice(3) : pattern;
  if (name.includes("/")) throw fail("find_files", "name_only", quote(name));
  const edge = (kind: string): Atom => ({ kind, repeat: "", negate: false, ranges: [] });
  return [[edge("^"), ...Array.from(name).map((c): Atom => "*?".includes(c)
    ? { kind: "c", repeat: c === "*" ? "*" : "", negate: true, ranges: [] } : one(c.codePointAt(0) ?? 0)), edge("$")]];
}

function one(code: number): Atom {
  return { kind: "c", repeat: "", negate: false, ranges: [[code, code]] };
}

function matches(alternatives: Atom[][], line: string, fold: boolean): boolean {
  // Each alternative runs as a set of states over the line at once: no backtracking, so no slow patterns.
  const chars = [...Array.from(line), ""]; // "" marks the end of the line
  for (const atoms of alternatives) {
    let active: boolean[] = new Array(atoms.length + 1).fill(false);
    for (const [pos, after] of chars.entries()) {
      active[0] = true; // a match may start at any position
      const code = after === "" ? -1 : after.codePointAt(0) ?? -1;
      const other = fold && /^[A-Za-z]$/.test(after) ? code ^ 32 : code; // ASCII only
      for (const [i, { kind, repeat }] of atoms.entries()) { // steps that read nothing only go forward
        const edge = kind === "^" && pos === 0 || kind === "$" && after === "";
        if (active[i] && (repeat === "?" || repeat === "*" || edge)) active[i + 1] = true;
      }
      if (active[atoms.length]) return true;
      const step: boolean[] = new Array(atoms.length + 1).fill(false);
      for (const [i, { kind, repeat, negate, ranges }] of atoms.entries()) {
        const inside = ranges.some(([lo, hi]) => lo <= code && code <= hi || lo <= other && other <= hi);
        if (!active[i] || kind !== "c" || after === "" || negate === inside) continue;
        step[i + 1] = true;
        step[i] = step[i] || repeat === "*" || repeat === "+"; // stay, to read another
      }
      active = step;
    }
  }
  return false;
}

function fit(rows: string[], maxBytes: number): number {
  // How many of the first rows fit in max_bytes of UTF-8, one line each; at least one, so a reply is never empty.
  let size = 0;
  for (const [count, row] of rows.entries()) {
    size += Buffer.byteLength(row, "utf8") + 1;
    if (size > maxBytes && count > 0) return count;
  }
  return rows.length;
}

function cut(line: string): string {
  const chars = Array.from(line);
  return chars.length <= MAX_LINE_CHARS ? line : chars.slice(0, MAX_LINE_CHARS).join("") + " [line cut]";
}

function quote(text: string): string {
  // Model text as a JSON string, cut short so an error cannot flood the context.
  const chars = Array.from(text);
  return JSON.stringify(chars.length <= MAX_QUOTE_CHARS ? text : chars.slice(0, MAX_QUOTE_CHARS).join("") + "...");
}

function fail(name: string, key: keyof typeof ERRORS, ...values: (string | number)[]): Error {
  const parts = ERRORS[key].split("{}"); // filled in order
  return new Error(name + ": " + parts.map((part, i) => (i > 0 ? String(values[i - 1]) : "") + part).join(""));
}
