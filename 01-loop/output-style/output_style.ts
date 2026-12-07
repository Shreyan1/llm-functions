// output_style - turn the user's choice of reply style into the style section of the system prompt.
//
//   const style = outputStyle("concise");                  // a built-in name, or the path of a style file
//   const role = CORE + "\n\n" + style.section;            // CORE holds the safety and tool rules; never replaced
//   const next = switchStyle(prompt, style.section, "explanatory");  // mid-session: new prompt, so a cache miss
//   const found = listStyles(".agents/output-styles");     // built-ins, then the folder's *.md files
//
// Returns { name, description, path, section }; switchStyle adds prompt and changed.
// Independent reference code. Not the source of any product.

import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";

type Style = { name: string; description: string; path: string; section: string };
type Listed = { name: string; description: string; path: string };
type Skipped = { path: string; reason: string };
type Switched = Style & { prompt: string; changed: boolean };

const SPACE = " \t\r\n"; // spelled out, so all three languages strip the same characters
const HEADING =
  "# How to write your replies\n\n" +
  "These rules change only how you write your replies. Every rule above still applies.\n\n";
const BUILT_IN = [ // [name, description, text]: each replaces the others, so each stands alone
  ["default", "Clear, complete replies: the result first, then the detail.",
    "Start with the answer or the result, then give the detail that supports it. Use short paragraphs, " +
    "and lists where there are several items. Put code, commands and file paths in backticks. After a " +
    "change, say what you changed and how you checked it. If you are not sure of something, say so."],
  ["concise", "Short replies: the result first, no preamble or recap.",
    "Keep replies short. The first sentence gives the result or the answer, and a simple question gets " +
    "one to three sentences. Leave out greetings, step-by-step narration and closing summaries. Still " +
    "write in full whatever the user asks for, and any error, failing test or warning they need in " +
    "order to act safely."],
  ["explanatory", "Adds a short Why: note on the choices behind each change.",
    "Start with the answer or the result, and put code, commands and file paths in backticks. Then add " +
    "a short note that starts with \"Why:\" and gives one to three points on the choices you made and " +
    "what in this project led to them, one sentence each. Leave the note out of one-line answers."],
] as const;
const KEYS = ["name", "description"] as const;
const MAX_NAME_CHARS = 64;
const MAX_DESCRIPTION_CHARS = 200;

export function outputStyle(choice: string, maxBytes = 4000): Style {
  if (maxBytes < 1) throw new Error("output_style: max_bytes must be 1 or more");
  if (typeof choice !== "string" || !strip(choice)) throw new Error("output_style: choice must not be empty");
  // 1. A built-in name, in any letter case, gives its fixed text.
  for (const [name, description, text] of BUILT_IN) {
    if (strip(choice).toLowerCase() === name) return { name, description, path: "", section: HEADING + text };
  }
  // 2. Anything else is the path of a style file.
  if (!existsSync(choice)) {
    const names = BUILT_IN.map((b) => b[0]).join(", ");
    throw new Error(`output_style: no built-in style or style file named "${choice}". Built-in styles: ${names}`);
  }
  const [style, reason] = readStyle(choice, maxBytes);
  if (reason || !style) throw new Error("output_style: " + choice + ": " + reason);
  return style;
}

export function listStyles(folder: string, maxBytes = 4000): { styles: Listed[]; skipped: Skipped[] } {
  if (maxBytes < 1) throw new Error("list_styles: max_bytes must be 1 or more");
  const styles: Listed[] = BUILT_IN.map(([name, description]) => ({ name, description, path: "" }));
  const skipped: Skipped[] = [];
  const owner = new Map<string, string>(); // lower-case name -> path of the file that has it
  // 5. List the folder's own *.md files in name order, one level deep. A missing folder is no error.
  if (!isFolder(folder)) return { styles, skipped };
  let entries: string[];
  try {
    entries = readdirSync(folder).sort();
  } catch {
    return { styles, skipped: [{ path: folder, reason: "cannot be read" }] };
  }
  for (const entry of entries) {
    if (entry.startsWith(".") || !entry.endsWith(".md")) continue; // hidden files, and files that are not styles
    const path = join(folder, entry);
    // 6. Read each file. A bad one is skipped with its reason, never fatal; the first of a name wins.
    const [style, why] = readStyle(path, maxBytes);
    let reason = why;
    const earlier = style ? owner.get(style.name.toLowerCase()) : undefined;
    if (!reason && style && earlier !== undefined) {
      reason = `the name "${style.name}" is already used by ${earlier}`;
    }
    if (reason || !style) {
      skipped.push({ path, reason });
      continue;
    }
    owner.set(style.name.toLowerCase(), path);
    styles.push({ name: style.name, description: style.description, path });
  }
  return { styles, skipped };
}

export function switchStyle(prompt: string, current: string, choice: string, maxBytes = 4000): Switched {
  // 7. The current section must be in the prompt exactly once, or the swap could hit the wrong text.
  const count = current ? prompt.split(current).length - 1 : 0;
  if (count === 0) throw new Error("switch_style: the current style section is not in the system prompt");
  if (count > 1) throw new Error("switch_style: the current style section is in the system prompt more than once");
  // 8. Swap in the new section. A changed prompt means the next request misses the prompt cache.
  const style = outputStyle(choice, maxBytes);
  const newPrompt = prompt.replace(current, () => style.section); // a function, so "$" in the text stays as it is
  return { ...style, prompt: newPrompt, changed: newPrompt !== prompt };
}

function readStyle(path: string, maxBytes: number): [Style | null, string] {
  // 3. Read the file: size checked before reading, UTF-8, front matter between two "---" lines.
  //    Returns [style, ""] or [null, the reason the file cannot be used].
  if (!isFile(path)) return [null, "not a file"];
  const size = statSync(path).size;
  if (size > maxBytes) return [null, `the file is ${size} bytes, over the limit of ${maxBytes}`];
  let text: string;
  try {
    text = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(readFileSync(path));
  } catch {
    return [null, "not UTF-8 text"];
  }
  if (text.startsWith("﻿")) text = text.slice(1); // some Windows editors start files with a BOM
  const lines = text.split("\n").map((line) => (line.endsWith("\r") ? line.slice(0, -1) : line));
  if (strip(lines[0]) !== "---") return [null, 'no front matter: the first line must be "---"'];
  let end = 0;
  for (let i = 1; i < lines.length && !end; i++) if (strip(lines[i]) === "---") end = i;
  if (!end) return [null, 'the front matter is not closed with a "---" line'];
  const [fields, reason] = frontMatter(lines, end);
  if (reason) return [null, reason];
  // 4. Check the fields and the body; the body becomes the section.
  const name = fields.get("name") ?? "";
  const description = fields.get("description") ?? "";
  if (!name) return [null, "no name in the front matter"];
  if (Array.from(name).length > MAX_NAME_CHARS) return [null, `the name is over ${MAX_NAME_CHARS} characters`];
  if (BUILT_IN.some((b) => b[0] === name.toLowerCase())) {
    return [null, `the name "${name}" is already a built-in style`];
  }
  if (!description) return [null, "no description in the front matter"];
  if (Array.from(description).length > MAX_DESCRIPTION_CHARS) {
    return [null, `the description is over ${MAX_DESCRIPTION_CHARS} characters`];
  }
  const body = strip(lines.slice(end + 1).join("\n"));
  if (!body) return [null, "no instructions after the front matter"];
  return [{ name, description, path, section: HEADING + body }, ""];
}

function frontMatter(lines: string[], end: number): [Map<string, string>, string] {
  // Plain "key: value" lines between lines[0] and lines[end]; blank lines and # comments are skipped.
  // Returns [fields, ""] or [empty, the reason]. Line numbers in reasons count from 1, as editors do.
  const fields = new Map<string, string>();
  for (let i = 1; i < end; i++) {
    const line = lines[i];
    if (!strip(line) || line.startsWith("#")) continue;
    const colon = line.indexOf(":"); // only the first colon, so values may hold colons
    if (colon < 0 || !strip(line.slice(0, colon)) || " \t".includes(line[0])) {
      return [new Map(), `line ${i + 1} of the front matter is not "key: value"`];
    }
    const key = strip(line.slice(0, colon));
    let value = strip(line.slice(colon + 1));
    if (!KEYS.some((k) => k === key)) {
      return [new Map(), `unknown key "${key}" on line ${i + 1}. The keys are name and description`];
    }
    if (fields.has(key)) return [new Map(), `"${key}" is given twice`];
    if (value.length >= 2 && value[0] === value[value.length - 1] && "\"'".includes(value[0])) {
      value = strip(value.slice(1, -1)); // one pair of quotes around the value, without escapes
    }
    fields.set(key, value);
  }
  return [fields, ""];
}

function strip(text: string): string {
  let start = 0;
  let end = text.length;
  while (start < end && SPACE.includes(text[start])) start++;
  while (end > start && SPACE.includes(text[end - 1])) end--;
  return text.slice(start, end);
}

function isFolder(path: string): boolean {
  return existsSync(path) && statSync(path).isDirectory();
}

function isFile(path: string): boolean {
  return existsSync(path) && statSync(path).isFile();
}
