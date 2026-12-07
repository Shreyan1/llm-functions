// suggest_rules - read past sessions and suggest allow rules for tool calls the user approved again and again.
//
//   const sessions = [{ path: "s1.jsonl", approved: ["call_1", "call_4"] }, { path: "s2.jsonl", approved: ["c7"] }];
//   const check = (name: string, args: string) => checkPermission(name, args, rules, { root }); // permission-rules
//   const found = suggestRules(sessions, check, { root }); // { suggestions: [...], withheld: [...], notes: [...] }
//
// Session files are JSON Lines as written by 04-sessions/session-resume. Nothing is written; the user picks.
// Independent reference code. Not the source of any product.

import { closeSync, openSync, readSync } from "node:fs";

type Check = (name: string, args: string) => { decision?: unknown };
type Options = { root?: string; minCount?: number; minSessions?: number; maxSessions?: number; maxBytes?: number };
type Group = { count: number; sessions: number; last: number; example: string; reason: string };
type Suggestion = { rule: string; count: number; sessions: number; example: string };
type Withheld = { subject: string; count: number; sessions: number; example: string; reason: string };
type Found = { suggestions: Suggestion[]; withheld: Withheld[]; notes: string[] };

// tool name -> [the argument a rule's pattern names, its kind], as in permission-rules
const FIELDS: { readonly [tool: string]: readonly [string, string] } = {
  shell: ["command", "shell"], bash: ["command", "shell"], read_file: ["path", "path"],
  write_file: ["path", "path"], edit_file: ["path", "path"], list_files: ["path", "path"],
} as const;
// Never suggested: commands that delete, change permissions, run other code, reach the network or rewrite history.
const NEVER = ["rm", "rmdir", "shred", "dd", "mkfs", "truncate", "chmod", "chown", "chgrp", "sudo", "su", "doas",
  "kill", "killall", "pkill", "shutdown", "reboot", "sh", "bash", "zsh", "fish", "eval", "exec", "source",
  "env", "xargs", "nohup", "timeout", "nice", "command", "find", "npx", "python", "python3", "node",
  "ruby", "perl", "php", "curl", "wget", "ssh", "scp", "rsync", "nc", "git push", "git reset",
  "git clean", "git checkout", "git restore", "git rebase", "npm publish", "cargo publish"] as const;
const OPERATORS = ";&|<>$`(){}\\\n\r";
// Path segments that look like secrets, keys or git internals: exact names, then endings, then words inside.
const SENSITIVE = [".git", ".ssh", ".aws", ".gnupg", ".netrc", ".npmrc", ".pypirc", "id_rsa", "id_ed25519"] as const;
const SENSITIVE_ENDS = [".pem", ".key", ".p12", ".pfx"] as const;
const SENSITIVE_WORDS = ["secret", "credential", "password"] as const;
const PLAIN = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._+-";
const SUBCOMMAND = "abcdefghijklmnopqrstuvwxyz0123456789-_:";
const BARE =
  "This tool has no argument a rule can name, so the only rule would be its bare name, which allows every call.";
const CHAINED = "The command chains, pipes, redirects or uses variables, so a prefix rule cannot describe it safely.";
const UNUSUAL = "It starts with a path, an assignment or unusual characters, so no safe pattern can be made from it.";
const OUTSIDE = "The path is outside the project, and rules are only suggested for paths inside it.";
const SECRET_END = "which looks like a secret, a key or git internals.";
const SHAPE = 'sessions must be a list of {"path": text, "approved": [call ids as text]}';

export function suggestRules(sessions: unknown, check: Check, options: Options = {}): Found {
  const { root = "", minCount = 3, minSessions = 2, maxSessions = 50, maxBytes = 2000000 } = options;
  // 1. Check the arguments.
  if (Math.min(minCount, minSessions, maxSessions, maxBytes) < 1) {
    throw fail("min_count, min_sessions, max_sessions and max_bytes must all be at least 1");
  }
  if (!Array.isArray(sessions)) throw fail(SHAPE);
  const groups = new Map<string, Group>();
  const notes: string[] = [];
  if (sessions.length > maxSessions) notes.push(`Read only the first ${maxSessions} of ${sessions.length} sessions.`);
  for (const [s, entry] of sessions.slice(0, maxSessions).entries()) {
    const ok = isObject(entry) && typeof entry.path === "string" && Array.isArray(entry.approved);
    if (!ok || !(entry.approved as unknown[]).every((i) => typeof i === "string")) throw fail(SHAPE);
    const calls = readCalls(entry.path as string, maxBytes, notes);
    // 4. Each approved call, once: generalise it, skip it if a rule already allows it, count it in its group.
    for (const callId of new Set(entry.approved as string[])) {
      const fn = calls.get(callId);
      if (!isObject(fn) || typeof fn.name !== "string") continue;
      const name = fn.name;
      const args = fn.arguments;
      const found = typeof args === "string" ? generalise(name, args, root) : null;
      if (found === null) continue;
      const [subject, example] = found;
      let reason = found[2];
      const decision = check(name, args as string).decision;
      if (decision === "allow") continue; // already covered: this call would not ask again
      if (decision === "deny") {
        reason = `Your current rules deny "${example}", so a rule for this group is not suggested.`;
      }
      const group = groups.get(subject) ?? { count: 0, sessions: 0, last: -1, example, reason: "" };
      groups.set(subject, group);
      group.count += 1;
      group.sessions += group.last !== s ? 1 : 0;
      group.last = s;
      group.reason = group.reason || reason; // one risky call withholds the whole group
    }
  }

  // 5. Keep groups above both thresholds, most approvals first; split into suggestions and withheld.
  const kept = [...groups].filter(([, g]) => g.count >= minCount && g.sessions >= minSessions);
  kept.sort(([, a], [, b]) => b.count - a.count || b.sessions - a.sessions);
  const suggestions = kept.filter(([, g]) => !g.reason)
    .map(([k, g]) => ({ rule: k, count: g.count, sessions: g.sessions, example: g.example }));
  const withheld = kept.filter(([, g]) => g.reason)
    .map(([k, g]) => ({ subject: k, count: g.count, sessions: g.sessions, example: g.example, reason: g.reason }));
  return { suggestions, withheld, notes };
}

function fail(message: string): Error {
  return new Error("suggest_rules: " + message);
}

function isObject(x: unknown): x is Record<string, unknown> {
  return typeof x === "object" && x !== null && !Array.isArray(x);
}

function readCalls(path: string, maxBytes: number, notes: string[]): Map<string, unknown> {
  // 2. Read the start of the file, up to max_bytes; a cut last line is dropped.
  let data = Buffer.alloc(maxBytes + 1);
  let got = 0;
  try {
    const fd = openSync(path, "r");
    let n = 1;
    while (got < data.length && n > 0) {
      n = readSync(fd, data, got, data.length - got, got);
      got += n;
    }
    closeSync(fd);
  } catch {
    throw fail("cannot read the session file " + path);
  }
  data = data.subarray(0, got);
  if (got > maxBytes) {
    data = data.subarray(0, data.lastIndexOf(0x0a, maxBytes - 1) + 1);
    notes.push(`Read only the start of ${path}, because it is larger than ${maxBytes} bytes.`);
  }
  // 3. Every tool call the session made, by id. Lines that are not message records are skipped.
  const calls = new Map<string, unknown>();
  for (const line of data.toString("utf8").split("\n")) {
    let record: unknown;
    try {
      record = JSON.parse(line);
    } catch {
      continue;
    }
    const message = isObject(record) && record.type === "message" ? record.message : null;
    if (!isObject(message) || message.role !== "assistant" || !Array.isArray(message.tool_calls)) continue;
    for (const call of message.tool_calls as unknown[]) {
      if (isObject(call) && typeof call.id === "string" && !calls.has(call.id)) calls.set(call.id, call.function);
    }
  }
  return calls;
}

function clip(text: string): string {
  const chars = Array.from(text);
  return chars.length > 120 ? chars.slice(0, 120).join("") + "..." : text;
}

function strip(text: string): string {
  return text.replace(/^[ \t\r\n]+|[ \t\r\n]+$/g, "");
}

function generalise(name: string, args: string, root: string): [string, string, string] | null {
  // One call -> [subject, example, reason]; reason "" means the subject is a rule worth suggesting.
  let parsed: unknown;
  try {
    parsed = strip(args) ? JSON.parse(args) : {};
  } catch {
    return null;
  }
  if (!(name in FIELDS)) return isObject(parsed) ? [name, clip(args), BARE] : null;
  const [field, kind] = FIELDS[name];
  const value = isObject(parsed) ? parsed[field] : null;
  if (typeof value !== "string" || !strip(value)) return null;
  const example = clip(value);
  if (kind === "shell") {
    const words = value.replaceAll("\t", " ").split(" ").filter((w) => w);
    const head = name + "(" + words[0].split("=")[0] + (words[0].includes("=") ? "=" : "") + " ...)"; // never a value
    if (Array.from(value).some((c) => OPERATORS.includes(c))) return [head, example, CHAINED];
    const program = words[0].startsWith("./") ? words[0].slice(2) : words[0];
    if (!program || "._+-".includes(program[0]) || Array.from(program).some((c) => !PLAIN.includes(c))) {
      return [head, example, UNUSUAL];
    }
    // The program, its subcommand if it has one, and the script name after `run`.
    let prefix = words.slice(0, 1);
    if (words.length > 1 && isSubcommand(words[1])) {
      prefix = words[1] === "run" && words.length > 2 && isSubcommand(words[2]) ? words.slice(0, 3) : words.slice(0, 2);
    }
    return [name + "(" + prefix.join(" ") + "*)", example, risky(prefix)];
  }
  const path = normalisePath(value, root);
  if (path === ".." || path.startsWith("/") || path.startsWith("../")) {
    return [name + "(outside the project)", example, OUTSIDE];
  }
  const segments = path.split("/");
  if (Array.from(segments[0]).some((c) => !PLAIN.includes(c))) {
    return [name + "(" + segments[0] + " ...)", example, UNUSUAL];
  }
  const rule = name + "(" + (segments.length > 1 ? segments[0] + "/**" : path) + ")";
  for (const seg of segments) {
    const low = seg.toLowerCase();
    if ((SENSITIVE as readonly string[]).includes(low) || low.startsWith(".env") ||
        SENSITIVE_ENDS.some((end) => low.endsWith(end)) || SENSITIVE_WORDS.some((word) => low.includes(word))) {
      return [rule, example, `A rule for this would also allow "${clip(path)}", ${SECRET_END}`];
    }
  }
  return [rule, example, ""];
}

function isSubcommand(word: string): boolean {
  const chars = Array.from(word);
  return chars.length <= 24 && chars[0] >= "a" && chars[0] <= "z" && chars.every((c) => SUBCOMMAND.includes(c));
}

function risky(prefix: string[]): string {
  // The rule "prefix*" is risky if it would match a NEVER command, or if any of its words starts one.
  const text = prefix.join(" ");
  const tails = prefix.map((_, i) => prefix.slice(i).join(" "));
  for (const never of NEVER) {
    if (never.startsWith(text) || tails.some((t) => t === never || t.startsWith(never + " "))) {
      return `A rule for this would also allow "${never}", which is on the never-suggest list of ` +
        "commands that delete, change permissions, run other code, reach the network or rewrite history.";
    }
  }
  return "";
}

function cleanPath(path: string): string {
  // Resolve . and .. by text alone, as permission-rules does.
  const absolute = path.startsWith("/");
  const stack: string[] = [];
  for (const segment of path.split("/")) {
    if (segment === ".." && stack.length > 0 && stack[stack.length - 1] !== "..") stack.pop();
    else if (segment !== "" && segment !== "." && (segment !== ".." || !absolute)) stack.push(segment);
  }
  return (absolute ? "/" : "") + stack.join("/") || ".";
}

function normalisePath(path: string, root: string): string {
  // Clean the path, then make a path inside `root` relative to it.
  const result = cleanPath(path);
  if (root && result.startsWith("/")) {
    const prefix = cleanPath(root).replace(/\/+$/, "") + "/";
    if ((result + "/").startsWith(prefix)) return result.slice(prefix.length) || ".";
  }
  return result;
}
