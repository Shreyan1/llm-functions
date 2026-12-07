// auto_memory - short notes the model keeps between sessions: a tool definition, its handler and the prompt text.
//
//   system += "\n\n" + memoryPrompt("memory.md");                    // at the start of a session
//   const reply = await llm(messages, [autoMemoryTool()]);            // the definition the model reads
//   const text = autoMemory("memory.md", call.function.arguments).text;   // send back as the tool result
//
// Returns {notes, text} and rewrites the file. Throws an Error whose text is for the model.
// Independent reference code. Not the source of any product.

import { existsSync, readFileSync, renameSync, writeFileSync } from "node:fs";

type Tool = { type: "function"; function: { name: string; description?: string; parameters?: unknown } };
type Args = Record<string, unknown>;
type AutoMemoryOptions = { maxNotes?: number; maxChars?: number };

const ACTIONS = ["add", "update", "remove"] as const;
const MIN_CHARS = 8; // shorter than this is a placeholder such as "ok" or "n/a", not a note
const MAX_QUOTE_CHARS = 60; // model text quoted back in an error is cut to this
const NOTE_NAMES = ["fact", "content", "text", "memory"] as const; // what other tools call the note
const KEY_PREFIXES = ["sk-", "sk_", "rk_", "ghp_", "gho_", "ghu_", "ghs_", "github_pat_", "glpat-",
  "xoxb-", "xoxp-", "AKIA", "ASIA", "AIza", "hf_", "npm_", "eyJ"] as const; // well-known key and token starts
const SECRET_WORDS = ["password", "passwd", "secret", "token", "api_key", "apikey", "api-key",
  "access_key", "private_key"] as const; // a secret when followed by ":" or "=" and a value
const HEADER = "# Memory\n";
const PROMPT = "Notes saved in earlier sessions with the memory tool. They may be out of date, so check a note " +
  "before relying on it, and update or remove it with the memory tool when it is wrong.\n\n";
const EXAMPLE = '{"action": "add", "note": "The tests need a local Redis server"}';
const ERRORS = { // every error text; each {} is filled in order
  not_json: "the arguments are not valid JSON. Send an object such as " + EXAMPLE + ".",
  not_object: "the arguments must be an object such as " + EXAMPLE + ".",
  no_action: "the arguments need an \"action\": \"add\", \"update\" or \"remove\".",
  bad_action: "the action {} is not known. Use \"add\", \"update\" or \"remove\".",
  renamed: "the note must be called \"note\". Rename {} to \"note\".",
  no_note: "the {} action needs a \"note\" string with the text to save.",
  no_old: "the {} action needs an \"old\" string that quotes the saved note it applies to.",
  short: "the note is too short to be useful. Write one short sentence, such as " +
    "\"The tests need a local Redis server\".",
  long: "the note is {} characters long. Keep it to one line of at most {} characters.",
  secret: "the note looks like it holds a secret, such as a password, key or token. Never save secrets " +
    "in memory. You may save where a secret is kept, such as \"The API key is in .env\".",
  duplicate: "a saved note already says this: {}. Update or remove that note instead of saving it twice.",
  full: "memory is full ({} notes). Remove a note that is out of date, or update one, before adding another.",
  no_match: "no saved note matches {}. Quote words from the note as it is saved.",
  many_match: "{} matches {} saved notes. Quote more of the note so that only one matches.",
} as const;

export function autoMemoryTool(maxNotes = 50, maxChars = 200): Tool {
  return {
    type: "function",
    function: {
      name: "memory",
      description:
        "Save short notes that you will see again at the start of future sessions. Save facts that " +
        "will still matter later and cannot be read from the project, such as the user's preferences, " +
        "corrections the user gave you, or how to run the tests. Do not save secrets such as passwords, " +
        "keys or tokens, and do not save details that only matter for the current task. " +
        "action \"add\" saves note as a new note. \"update\" replaces the saved note quoted in old " +
        "with note. \"remove\" deletes the saved note quoted in old. " +
        "Each note is one line of at most " + maxChars + " characters, and at most " + maxNotes +
        " notes are kept.",
      parameters: {
        type: "object",
        properties: {
          action: { type: "string", enum: [...ACTIONS] },
          note: { type: "string", description: "The note, one line. Needed for add and update." },
          old: { type: "string", description: "Words from the saved note to change or remove, enough to pick one." },
        },
        required: ["action"],
      },
    },
  };
}

export function memoryPrompt(path: string): string {
  // The notes as text for the next session's prompt; "" when there are none.
  const notes = readNotes(path);
  return notes.length ? PROMPT + notes.map((note) => "- " + note).join("\n") : "";
}

export function autoMemory(path: string, arguments_: string, options: AutoMemoryOptions = {}):
  { notes: string[]; text: string } {
  const maxNotes = options.maxNotes ?? 50;
  const maxChars = options.maxChars ?? 200;
  if (maxNotes < 1) throw new Error("auto_memory: max_notes must be 1 or more");
  if (maxChars < MIN_CHARS) throw new Error("auto_memory: max_chars must be " + MIN_CHARS + " or more");
  // 1. Parse the arguments: a JSON object with an action.
  let args: unknown;
  try {
    args = JSON.parse(arguments_);
  } catch {
    throw fail("not_json");
  }
  if (!isObject(args)) throw fail("not_object");
  if (typeof args.action !== "string") throw fail("no_action");
  const action = trim(args.action).toLowerCase();
  if (!(ACTIONS as readonly string[]).includes(action)) throw fail("bad_action", quote(args.action));

  // 2. Read the saved notes, then check the new note: long enough, short enough, no secret.
  const notes = readNotes(path);
  const keys = notes.map(key); // the comparison form of each note
  const note = action !== "remove" ? checkNote(args, action, maxChars) : "";
  // 3. Find the note that old quotes; remove may name it in note, since it can only mean that one.
  let target = -1;
  if (action !== "add") {
    let old = args.old;
    if (action === "remove" && typeof old !== "string") old = args.note;
    target = findNote(keys, old, action);
  }
  // 4. Refuse a repeat of another note, and a new note when memory is full.
  const same = note && keys.includes(key(note)) ? keys.indexOf(key(note)) : target;
  if (same !== target) throw fail("duplicate", quote(notes[same]));
  if (action === "add" && notes.length >= maxNotes) throw fail("full", notes.length);

  // 5. Apply the change, write the whole file, and say what changed.
  const changed = [...notes];
  let text: string;
  if (action === "add") {
    changed.push(note);
    text = "Added note: " + note;
  } else if (action === "update") {
    changed[target] = note;
    text = "Updated note: " + notes[target] + "\nIt now reads: " + note;
  } else {
    changed.splice(target, 1);
    text = "Removed note: " + notes[target];
  }
  writeNotes(path, changed);
  return { notes: changed, text: text + "\nMemory holds " + changed.length + " of " + maxNotes + " notes." };
}

function checkNote(args: Args, action: string, maxChars: number): string {
  const raw = args.note;
  if (typeof raw !== "string") {
    const other = NOTE_NAMES.find((name) => typeof args[name] === "string");
    throw other ? fail("renamed", quote(other)) : fail("no_note", action);
  }
  let note = raw.split(/[ \t\r\n]+/).filter((part) => part).join(" "); // one line, single spaces
  if (note.startsWith("- ") || note.startsWith("* ")) note = note.slice(2); // small models often add a list bullet
  const length = Array.from(note).length; // code points, not UTF-16 units
  if (length < MIN_CHARS || !/\p{L}/u.test(note)) throw fail("short");
  if (length > maxChars) throw fail("long", length, maxChars);
  if (looksSecret(note)) throw fail("secret");
  return note;
}

function findNote(keys: string[], old: unknown, action: string): number {
  // The one note whose words equal old's, else the one that contains them in order.
  if (typeof old !== "string" || !key(old)) throw fail("no_old", action);
  const wanted = key(old);
  let found = keys.flatMap((k, n) => (k === wanted ? [n] : []));
  if (found.length === 0) found = keys.flatMap((k, n) => ((" " + k + " ").includes(" " + wanted + " ") ? [n] : []));
  if (found.length === 0) throw fail("no_match", quote(old));
  if (found.length > 1) throw fail("many_match", quote(old), found.length);
  return found[0];
}

function looksSecret(note: string): boolean {
  // Simple patterns: a private key block, a well-known key prefix, a password in a URL, "password=...".
  if (note.includes("-----BEGIN")) return true;
  for (const word of note.split(/[^A-Za-z0-9_-]+/)) { // runs of the characters keys and tokens are made of
    if (word.length >= 20 && KEY_PREFIXES.some((p) => word.startsWith(p)) && /[0-9]/.test(word)) return true;
  }
  for (const word of note.split(" ")) {
    const at = word.indexOf("://");
    const host = at < 0 ? "" : word.slice(at + 3).split("/")[0]; // user:password@host:port, or ""
    if (host.includes("@") && host.split("@")[0].includes(":")) return true;
  }
  const lower = note.toLowerCase();
  for (let start = 0; start < lower.length; start++) {
    for (const name of SECRET_WORDS) {
      if (lower.startsWith(name, start)) {
        const rest = lower.slice(start + name.length).replace(/^[ "']+/, "");
        const value = rest.slice(1).replace(/^[ "']+/, "").slice(0, 1);
        if ((rest[0] === ":" || rest[0] === "=") && /^[a-z0-9]$/.test(value)) return true;
      }
    }
  }
  return false;
}

function key(text: string): string {
  // The comparison form: lower-case words of letters and digits, so case and punctuation do not matter.
  return text.toLowerCase().split(/[^\p{L}\p{N}]+/u).filter((run) => run).join(" "); // letters, digits: any script
}

function readNotes(path: string): string[] {
  // Notes are "- " lines. Blank lines and headings are allowed; any other line means it is not our file.
  if (!existsSync(path)) return [];
  let text: string;
  try {
    text = new TextDecoder("utf-8", { fatal: true }).decode(readFileSync(path)); // drops a leading BOM
  } catch {
    throw new Error("auto_memory: cannot read " + path + " as UTF-8 text");
  }
  const notes: string[] = [];
  for (const raw of text.split("\n")) {
    const line = trim(raw);
    if (line.startsWith("- ") || line.startsWith("* ")) {
      notes.push(trim(line.slice(2)));
    } else if (line && !line.startsWith("#")) {
      throw new Error("auto_memory: " + path + " has a line that is not a note: " + quote(line) +
        ". Give the memory tool a file of its own.");
    }
  }
  return notes;
}

function writeNotes(path: string, notes: string[]): void {
  // Write a new file and rename it over the old one, so a crash never leaves half a file.
  const text = HEADER + (notes.length ? "\n" + notes.map((note) => "- " + note + "\n").join("") : "");
  try {
    writeFileSync(path + ".tmp", text);
    renameSync(path + ".tmp", path);
  } catch {
    throw new Error("auto_memory: cannot write " + path);
  }
}

function trim(text: string): string {
  return text.replace(/^[ \t\r\n]+|[ \t\r\n]+$/g, "");
}

function isObject(value: unknown): value is Args {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function quote(text: string): string {
  // Model text as a JSON string, cut short so an error cannot flood the context.
  const chars = Array.from(text);
  return JSON.stringify(chars.length <= MAX_QUOTE_CHARS ? text : chars.slice(0, MAX_QUOTE_CHARS).join("") + "...");
}

function fail(key: keyof typeof ERRORS, ...values: (string | number)[]): Error {
  // Fill each {} in order. Not a template, because the example JSON in the texts has braces of its own.
  const parts = ERRORS[key].split("{}");
  return new Error("auto_memory: " + parts[0] + parts.slice(1).map((part, i) => String(values[i]) + part).join(""));
}
