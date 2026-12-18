// edit_file - change a file by replacing one exact piece of its text: a tool definition and its handler.
//
//   const reply = await llm(messages, [editFileTool()]);   // the definition the model reads
//   editFile("app.py", "PORT = 8080", "PORT = 9090");      // -> "Replaced 1 occurrence in app.py."
//   editFile("notes.md", "", "# Notes\n");                 // empty old text: create a new file
//
// Returns a short text for the model. Throws an Error whose text is for the model too. No model calls.
// Independent reference code. Not the source of any product.

import { randomBytes } from "node:crypto";
import {
  closeSync, constants, existsSync, fchmodSync, fsyncSync, openSync, readFileSync, readlinkSync, realpathSync,
  renameSync, statSync, unlinkSync, writeFileSync,
} from "node:fs";
import { basename, dirname, join, resolve, sep } from "node:path";

type Tool = { type: "function"; function: { name: string; description?: string; parameters?: unknown } };
type EditOptions = { replaceAll?: boolean; root?: string };

export function editFileTool(): Tool {
  return {
    type: "function",
    function: {
      name: "edit_file",
      description:
        "Change a file by replacing one exact piece of its text with new text. " +
        "Copy old_text from the file exactly, with the same spaces, tabs and line breaks, " +
        "and without line numbers. " +
        "old_text must appear exactly once in the file: if it appears more than once, " +
        "add more of the surrounding lines, or set replace_all to true to change every copy. " +
        "Keep old_text short: the lines you change plus a line or two around them. " +
        "To create a new file, leave old_text empty and put the whole file in new_text.",
      parameters: {
        type: "object",
        properties: {
          path: { type: "string", description: "Path of the file, relative to the project directory." },
          old_text: { type: "string", description: "The exact text to replace, copied from the file." },
          new_text: { type: "string", description: "The text to put in its place." },
          replace_all: { type: "boolean", description: "Replace every copy of old_text. Default false." },
        },
        required: ["path", "old_text", "new_text"],
      },
    },
  };
}

const MAX_LINE_CHARS = 200; // quoted lines are cut, so a minified file cannot flood the context
const LINE_NUMBER = /^ *[0-9]+ *(\t|[|:→] ?)/; // "  12\t", "12: ", "12| " from a numbered listing
const ERRORS = { // every error text; each {} is filled in order
  same: "old_text and new_text are the same, so there is nothing to change.",
  outside: "{} is outside the project directory; only files inside it can be edited.",
  missing: "{} does not exist. Check the path, or leave old_text empty to create a new file.",
  no_dir: "cannot create {} because its directory does not exist.",
  is_dir: "{} is a directory, not a file.",
  exists: "{} already exists, so old_text cannot be empty. Put the exact text you want to replace in old_text.",
  not_utf8: "{} is not valid UTF-8 text, so it cannot be edited with this tool.",
  many: "old_text appears {} times in {}. Include more of the surrounding lines in old_text so that it matches " +
    "only one place, or set replace_all to true to change all {}.",
  loose: "old_text was not found exactly in {}, and if trailing whitespace is ignored it matches {} places. " +
    "Copy old_text exactly and include more of the surrounding lines.",
  already: "old_text was not found in {}, but the file already contains new_text, so the edit seems to have " +
    "been made already. Read the file before trying again.",
  numbers: "old_text was not found in {}. Its lines start with line numbers, which are shown when a file is " +
    "read but are not part of the file. Remove them from old_text and new_text.",
  indent: "old_text was not found in {}. It matches the file from line {} if indentation is ignored, but line {} " +
    "of the file is {} where old_text has {}. Copy tabs and spaces exactly.",
  near: "old_text was not found in {}. Line {} of the file contains its first line: {}. " +
    "Read the file again and copy old_text exactly, including spaces and line breaks.",
  not_found: "old_text was not found in {}. " +
    "Read the file again and copy old_text exactly, including spaces and line breaks.",
} as const;

export function editFile(path: string, oldText: string, newText: string, options: EditOptions = {}): string {
  // 1. Refuse an edit that changes nothing.
  if (oldText === newText) throw fail("same");

  // 2. Resolve the path, following links, and refuse anything outside root.
  const target = resolveInside(options.root ?? ".", path);

  // 3. A missing file is created when old is empty; an existing file is never overwritten.
  if (!existsSync(target)) {
    if (oldText !== "") throw fail("missing", path);
    if (!isDirectory(dirname(target))) throw fail("no_dir", path);
    save(target, "", newText, "\n");
    return "Created " + path + ".";
  }
  if (isDirectory(target)) throw fail("is_dir", path);
  if (oldText === "") throw fail("exists", path);

  // 4. Read the file as UTF-8 and give the model's text the file's line endings.
  let text: string;
  try {
    // ignoreBOM keeps a byte order mark as text, as Python and Rust do.
    text = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(readFileSync(target));
  } catch {
    throw fail("not_utf8", path);
  }
  const eol = text.includes("\r\n") ? "\r\n" : "\n";
  const old = oldText.split("\r\n").join("\n").split("\n").join(eol);
  const replacement = newText.split("\r\n").join("\n").split("\n").join(eol);
  if (old === replacement) throw fail("same");

  // 5. Exact match: exactly once, or every copy with replace_all.
  const count = text.split(old).length - 1;
  if (count > 1 && !options.replaceAll) throw fail("many", count, path, count);
  if (count > 0) {
    // split/join, not String.replace, which reads "$&" in the new text as a pattern.
    save(target, text, text.split(old).join(replacement), eol); // every copy, the only one when count is 1
    return count > 1 ? "Replaced " + count + " occurrences in " + path + "." : "Replaced 1 occurrence in " + path + ".";
  }

  // 6. Compare whole lines with trailing whitespace ignored. Applied only when exactly one place matches.
  const lines = text.split("\n");
  const lf = old.split("\r\n").join("\n");
  const whole = lf.endsWith("\n"); // old ends with a line break, so the match takes the file's one too
  const wanted = (whole ? lf.slice(0, -1) : lf).split("\n");
  const found = findLines(lines, wanted, rstrip);
  if (found.length > 1) throw fail("loose", path, found.length);
  if (found.length === 1) {
    const i = found[0], j = found[0] + wanted.length;
    const start = lines.slice(0, i).reduce((sum, line) => sum + line.length + 1, 0);
    let end = lines.slice(i, j).reduce((sum, line) => sum + line.length + 1, start); // just past the last matched line
    if (!whole || j === lines.length) end -= lines[j - 1].endsWith("\r") ? 2 : 1; // stop before its line ending
    save(target, text, text.slice(0, start) + replacement + text.slice(end), eol);
    return "Replaced 1 occurrence in " + path + " (matched after ignoring trailing whitespace).";
  }

  // 7. Explain the miss. Never repaired: a wrong guess would write garbage into the file.
  throw explainMiss(text, lines, wanted, replacement, path);
}

function resolveInside(root: string, path: string): string {
  const realRoot = realpathSync(root);
  let target = resolve(realRoot, path);
  for (let hops = 0; hops < 40; hops++) { // follow links even to a missing file, so creating cannot escape root
    let link: string;
    try {
      link = readlinkSync(target);
    } catch {
      break; // not a link
    }
    target = resolve(realpathSync(dirname(target)), link);
  }
  if (existsSync(target)) {
    target = realpathSync(target);
  } else if (isDirectory(dirname(target))) {
    target = join(realpathSync(dirname(target)), basename(target));
  }
  const inside = target === realRoot || target.startsWith(realRoot.endsWith(sep) ? realRoot : realRoot + sep);
  if (!inside) throw fail("outside", path);
  return target;
}

function explainMiss(text: string, lines: string[], wanted: string[], replacement: string, path: string): Error {
  //    a. The new text is already there: a small model repeating an edit that worked. Under 20 code points
  //       it would often be there by chance.
  if (Array.from(strip(replacement)).length >= 20 && text.includes(replacement)) return fail("already", path);
  //    b. Line numbers copied from a file listing.
  const numbered = wanted.every((line) => LINE_NUMBER.test(line) || strip(line) === "");
  if (numbered && findLines(lines, wanted.map((line) => line.replace(LINE_NUMBER, "")), rstrip).length > 0) {
    return fail("numbers", path);
  }
  //    c. Different indentation: quote the first line that differs.
  const found = findLines(lines, wanted, strip);
  if (found.length === 1) {
    const i = found[0];
    const k = wanted.findIndex((line, k) => rstrip(lines[i + k]) !== rstrip(line));
    return fail("indent", path, i + 1, i + k + 1, quote(lines[i + k].replace(/\r$/, "")), quote(wanted[k]));
  }
  //    d. Point at the first file line that contains the first non-blank line of old.
  const first = wanted.map(strip).find((line) => line !== "") ?? "";
  const n = lines.findIndex((line) => first !== "" && line.includes(first));
  if (n >= 0) return fail("near", path, n + 1, quote(lines[n].replace(/\r$/, "")));
  return fail("not_found", path);
}

function findLines(lines: string[], wanted: string[], key: (line: string) => string): number[] {
  // Start indexes where `wanted` equals consecutive `lines` once both go through `key`.
  const keys = wanted.map(key);
  if (keys.every((k) => k === "")) return []; // blank lines alone match far too many places
  const fileKeys = lines.map(key);
  const found: number[] = [];
  for (let i = 0; i + keys.length <= lines.length; i++) {
    if (keys.every((k, j) => fileKeys[i + j] === k)) found.push(i);
  }
  return found;
}

function save(target: string, text: string, result: string, eol: string): void {
  // Keep the final newline if the file had one: models often drop it when they edit the last line.
  if (text.endsWith("\n") && result !== "" && !result.endsWith("\n")) result += eol;
  // Write a new file beside the target and rename it over, so a crash leaves the old file or the new one.
  // The temporary name is random, and O_EXCL creates it only if nothing has that name, not even a link,
  // so a planted link cannot send the write outside the project.
  const temp = `${target}.${randomBytes(8).toString("hex")}.edit-tmp`;
  const fd = openSync(temp, constants.O_WRONLY | constants.O_CREAT | constants.O_EXCL, 0o666);
  try {
    try {
      const old = statSync(target, { throwIfNoEntry: false });
      if (old) fchmodSync(fd, old.mode & 0o7777); // keep the file's permissions
      writeFileSync(fd, result, "utf8");
      fsyncSync(fd);
    } finally {
      closeSync(fd);
    }
    renameSync(temp, target);
  } catch (e) {
    if (existsSync(temp)) unlinkSync(temp);
    throw e;
  }
}

function fail(key: keyof typeof ERRORS, ...values: (string | number)[]): Error {
  const parts = ERRORS[key].split("{}");
  return new Error("edit_file: " + parts.map((part, i) => (i > 0 ? String(values[i - 1]) : "") + part).join(""));
}

function quote(line: string): string {
  // The line as a JSON string, so a tab shows as \t. Cut by code points, as Python and Rust do.
  const chars = Array.from(line);
  return JSON.stringify(chars.length <= MAX_LINE_CHARS ? line : chars.slice(0, MAX_LINE_CHARS).join("") + " [...]");
}

function isDirectory(path: string): boolean {
  return statSync(path, { throwIfNoEntry: false })?.isDirectory() ?? false;
}

// Whitespace is " \t\r\n", spelled out so all three languages agree. A loop, as a regex anchored at the end is slow.
function rstrip(line: string): string {
  let end = line.length;
  while (end > 0 && " \t\r\n".includes(line[end - 1])) end--;
  return line.slice(0, end);
}

function strip(line: string): string {
  return rstrip(line).replace(/^[ \t\r\n]+/, "");
}
