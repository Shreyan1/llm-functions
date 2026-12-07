// skills - find Agent Skills (folders with a SKILL.md), index them for the system prompt, load one by name.
//
//   const found = skills([project + "/.agents/skills", home + "/.agents/skills"]);  // earlier folders win a clash
//   system += "\n\n" + found.text; if (found.tool) tools.push(found.tool);
//   const result = loadSkill(found.skills, call.function.arguments);              // result.content: the tool result
//
// Returns { text, tool, skills: [{ name, description, path }], skipped: [{ path, reason }] }.
// Independent reference code. Not the source of any product.

import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join } from "node:path";

type Skill = { name: string; description: string; path: string };
type Skipped = { path: string; reason: string };
type Tool = { type: "function"; function: { name: string; description: string; parameters: object } };
type Found = { text: string; tool: Tool | null; skills: Skill[]; skipped: Skipped[] };
type Fields = Map<string, string | null>; // null: a broken quoted string
type Options = { maxIndexChars?: number; maxSkillBytes?: number };

const NAME_CHARS = "abcdefghijklmnopqrstuvwxyz0123456789-";
const MAX_NAME_CHARS = 64; // this limit and the next come from the Agent Skills specification
const MAX_DESCRIPTION_CHARS = 1024;
const MIN_DESCRIPTION_CHARS = 40; // the index shortens descriptions down to this, and only then drops skills
const LINE_EXTRA = 5; // "\n- " before a name and ": " after it
const BLOCK = ["|", ">", "|-", ">-", "|+", ">+"] as const; // YAML block scalars: the text is on the lines below
const TRUE = ["true", "yes", "on"] as const;
const INTRO =
  "Skills are instructions for particular tasks. When a task matches a skill below, call load_skill " +
  "with its name before you start, then follow the instructions it returns. Skills you can load:";

export function skills(
  folders: readonly string[],
  { maxIndexChars = 4000, maxSkillBytes = 20000 }: Options = {},
): Found {
  if (maxIndexChars < 1) throw new Error("skills: max_index_chars must be 1 or more");
  if (maxSkillBytes < 1) throw new Error("skills: max_skill_bytes must be 1 or more");
  const found: Skill[] = [];
  const skipped: Skipped[] = [];
  const owner = new Map<string, string>(); // name -> path of the skill that has it
  for (const folder of folders) {
    // 1. List the skill folders: each visible subfolder holding a SKILL.md, in name order.
    if (!isFolder(folder)) continue; // agents look in several places, and most of them do not exist
    let entries: string[];
    try {
      entries = readdirSync(folder).sort();
    } catch {
      skipped.push({ path: folder, reason: "cannot be read" });
      continue;
    }
    for (const entry of entries) {
      const path = join(folder, entry, "SKILL.md");
      if (entry.startsWith(".") || !existsSync(path)) continue; // hidden folders, and files or folders not skills
      // 2. Read and check each skill. A bad one is reported and skipped, never fatal.
      const [fields, , why] = readSkill(path, maxSkillBytes);
      let reason = why || check(fields, entry);
      const name = fields.get("name") ?? "";
      const earlier = owner.get(name);
      if (!reason && earlier !== undefined) reason = "name already used by " + earlier; // the earlier folder wins
      if (reason) {
        skipped.push({ path, reason });
        continue;
      }
      owner.set(name, path);
      found.push({ name, description: fields.get("description") ?? "", path });
    }
  }
  const text = fitIndex(found, maxIndexChars, skipped);
  const tool = found.length ? loadSkillTool(found.map((s) => s.name)) : null;
  return { text, tool, skills: found, skipped };
}

function fitIndex(found: Skill[], maxChars: number, skipped: Skipped[]): string {
  // 3. Fit the index into max_chars. Drop skills from the end only if 40 characters each will not fit,
  //    then cut the longest descriptions to one shared limit, so short ones stay whole.
  const size = (s: string) => Array.from(s).length; // code points, not UTF-16 units
  let base = size(INTRO) + found.reduce((sum, s) => sum + LINE_EXTRA + size(s.name), 0);
  let need = base + found.reduce((sum, s) => sum + Math.min(size(s.description), MIN_DESCRIPTION_CHARS), 0);
  while (found.length > 0 && need > maxChars) {
    const gone = found[found.length - 1];
    found.pop();
    skipped.push({ path: gone.path, reason: "no room in the index" });
    base -= LINE_EXTRA + size(gone.name);
    need -= LINE_EXTRA + size(gone.name) + Math.min(size(gone.description), MIN_DESCRIPTION_CHARS);
  }
  if (!found.length) return "";
  let room = maxChars - base;
  let limit = MAX_DESCRIPTION_CHARS;
  const lengths = found.map((s) => size(s.description)).sort((a, b) => a - b);
  for (const [i, length] of lengths.entries()) {
    const share = Math.floor(room / (lengths.length - i)); // an even share for this and every longer one
    if (length > share) {
      limit = share;
      break;
    }
    room -= length;
  }
  return [INTRO, ...found.map((s) => "- " + s.name + ": " + clip(s.description, limit))].join("\n");
}

export function loadSkill(found: readonly Skill[], args: string, { maxSkillBytes = 20000 }: Options = {}) {
  if (maxSkillBytes < 1) throw new Error("load_skill: max_skill_bytes must be 1 or more");
  if (!found.length) throw new Error("load_skill: there are no skills to load");
  const byName = new Map(found.map((s) => [s.name, s]));
  const names = [...byName.keys()].join(", ");
  // 4. Read the name. Small models send "", a bare string, plain text, or "skill" in place of "name".
  let value: unknown;
  try {
    value = strip(args) ? JSON.parse(args) : "";
  } catch {
    value = args; // not JSON, so take the text itself as the name
  }
  if (typeof value === "object" && value !== null && !Array.isArray(value)) {
    const obj = value as Record<string, unknown>;
    value = typeof obj.name === "string" ? obj.name : typeof obj.skill === "string" ? obj.skill : "";
  }
  if (typeof value !== "string" || !strip(value)) {
    const how = `load_skill needs a JSON object such as {"name": "${found[0].name}"}. Skills you can load: `;
    return { name: "", content: how + names + "." };
  }
  // 5. Match it, forgiving case, a leading / $ or @, and spaces or underscores for hyphens.
  const asked = strip(value).replace(/^[/$@]+/, "").toLowerCase().replaceAll(" ", "-").replaceAll("_", "-");
  const skill = byName.get(asked);
  if (!skill) {
    return { name: "", content: `No skill is named "${clip(strip(value), 60)}". Skills you can load: ${names}.` };
  }
  // 6. Read SKILL.md again, so edits since the start count, and return its body without the front matter.
  const [, body, reason] = readSkill(skill.path, maxSkillBytes);
  if (reason) return { name: "", content: `The skill "${skill.name}" could not be loaded: ${reason}.` };
  const head = `<skill name="${skill.name}">\nSkill folder: ${dirname(skill.path)}\n` +
    "Relative paths in these instructions start from that folder.";
  return { name: skill.name, content: head + "\n\n" + body + "\n</skill>" };
}

function loadSkillTool(names: string[]): Tool {
  // A fresh definition each call. The enum keeps the model to names that exist.
  return {
    type: "function",
    function: {
      name: "load_skill",
      description: "Load the full instructions of one skill listed in the system prompt. " +
        "Call it when a task matches the skill's description, before you start the task.",
      parameters: {
        type: "object",
        properties: {
          name: { type: "string", enum: names, description: "The skill's name, exactly as listed." },
        },
        required: ["name"],
      },
    },
  };
}

function readSkill(path: string, maxBytes: number): [Fields, string, string] {
  // Returns [front matter fields, body, ""] or [empty, "", the reason the file cannot be used].
  const none: Fields = new Map();
  if (!existsSync(path)) return [none, "", "not found"];
  if (!statSync(path).isFile()) return [none, "", "not a file"];
  // checked before reading, so a huge file is never read
  if (statSync(path).size > maxBytes) return [none, "", "over the size limit"];
  let data: Buffer;
  try {
    data = readFileSync(path);
  } catch {
    return [none, "", "cannot be read"];
  }
  let text: string;
  try {
    text = new TextDecoder("utf-8", { fatal: true }).decode(data); // removes a leading BOM, as some editors write
  } catch {
    return [none, "", "not UTF-8 text"];
  }
  const lines = text.split("\n").map((line) => (line.endsWith("\r") ? line.slice(0, -1) : line));
  if (rstrip(lines[0]) !== "---") return [none, "", "no front matter"];
  const end = lines.findIndex((line, i) => i > 0 && rstrip(line) === "---");
  if (end < 0) return [none, "", "front matter is not closed"];
  const body = strip(lines.slice(end + 1).join("\n"));
  if (!body) return [none, "", "no instructions after the front matter"];
  return [frontMatter(lines.slice(1, end)), body, ""];
}

function frontMatter(lines: string[]): Fields {
  // Top-level "key: value" lines; indented lines continue the key above. Enough YAML for these fields.
  const parts = new Map<string, string[]>();
  let key = "";
  for (const line of lines) {
    if (!strip(line) || strip(line).startsWith("#")) continue;
    if (line[0] === " " || line[0] === "\t") {
      if (key) parts.get(key)?.push(strip(line));
      continue;
    }
    const colon = line.indexOf(":"); // only the first colon, so "Use when: ..." stays whole
    key = strip(colon < 0 ? line : line.slice(0, colon));
    parts.set(key, [colon < 0 ? "" : strip(line.slice(colon + 1))]);
  }
  return new Map([...parts].map(([k, values]) => [k, scalar(values)]));
}

function check(fields: Fields, folder: string): string {
  // The reason a skill breaks the specification, or "".
  for (const key of ["name", "description"]) {
    if (fields.get(key) === null) return key + " is not a valid quoted string";
  }
  const name = fields.get("name") ?? "";
  const description = fields.get("description") ?? "";
  if (!name) return "no name";
  if (Array.from(name).length > MAX_NAME_CHARS || name.startsWith("-") || name.endsWith("-") ||
      name.includes("--") || Array.from(name).some((c) => !NAME_CHARS.includes(c))) {
    return "name must be 1 to 64 lowercase letters, digits and single hyphens";
  }
  if (name !== folder) return `name "${name}" does not match the folder name`;
  if (!description) return "no description";
  if (Array.from(description).length > MAX_DESCRIPTION_CHARS) return "description is over 1024 characters";
  const truth: readonly string[] = TRUE;
  if (truth.includes((fields.get("disable-model-invocation") ?? "").toLowerCase())) {
    return "disable-model-invocation is set";
  }
  return "";
}

function scalar(values: string[]): string | null {
  // One YAML value as one line of text, or null for a broken quoted string.
  let text = values.join(" ");
  const block: readonly string[] = BLOCK;
  if (text.startsWith('"')) {
    try {
      text = JSON.parse(text); // a JSON string is a YAML double-quoted string
    } catch {
      return null;
    }
  } else if (text.startsWith("'")) {
    if (text.length < 2 || !text.endsWith("'")) return null;
    text = text.slice(1, -1).replaceAll("''", "'");
  } else if (block.includes(values[0])) {
    text = values.slice(1).join(" ");
  } else {
    text = text.split(" #")[0]; // a comment after a plain value
  }
  return text.split(/[ \t\r\n]+/).filter((p) => p).join(" ");
}

function clip(text: string, limit: number): string {
  const chars = Array.from(text); // code points, not UTF-16 units
  return chars.length <= limit ? text : chars.slice(0, limit - 3).join("") + "...";
}

function isFolder(path: string): boolean {
  return existsSync(path) && statSync(path).isDirectory();
}

function strip(text: string): string {
  return text.replace(/^[ \t\r\n]+|[ \t\r\n]+$/g, ""); // same characters as the other two languages
}

function rstrip(text: string): string {
  return text.replace(/[ \t\r\n]+$/, "");
}
