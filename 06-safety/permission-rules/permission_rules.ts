// permission_rules - decide whether a tool call is allowed, needs the user's approval, or is denied.
//
//   const rules = { allow: ["read_file", "shell(git status*)"], ask: [], deny: ["edit_file(.env)"] };
//   const call = message.tool_calls[0].function;
//   const verdict = checkPermission(call.name, call.arguments, rules, { root: "/home/me/project" });
//
// Returns { decision: "allow" | "ask" | "deny", rule, reason }; throws on a malformed rule.
// Matching shell text is a convenience, not a security boundary. Run tools in a sandbox.
// Independent reference code. Not the source of any product.

type Fields = { readonly [tool: string]: readonly [string, string] };
type Verdict = { decision: string; rule: string; reason: string };
type Rule = [string, string, string, string | null, boolean]; // [decision, text, tool, pattern or null, anywhere]
type Options = { default?: string; fields?: Fields; root?: string };

// tool name -> [the argument a rule's pattern is matched against, how it is matched]
const DEFAULT_FIELDS: Fields = { shell: ["command", "shell"], bash: ["command", "shell"], read_file: ["path", "path"],
  write_file: ["path", "path"], edit_file: ["path", "path"], list_files: ["path", "path"] } as const;
// Strictness. 1 is kept for "allowed only by the default", which outranks "allowed by a rule".
const RANK: { readonly [decision: string]: number } = { allow: 0, ask: 2, deny: 3 } as const;
// What the rules cannot see into, by level: 1 redirection, 2 assignment, 3 substitution, 4 unclosed;
// 5 is for paths: outside the root, where only a rule that names the path may allow it.
const HIDDEN = ["",
  "The command redirects input or output with < or >, which these rules cannot check, " +
  "so it needs the user's approval.",
  "The command sets environment variables before it runs, which these rules cannot check, " +
  "so it needs the user's approval.",
  "The command contains $(...), backticks or <(...), which these rules cannot check, " +
  "so it needs the user's approval.",
  "The command has an unclosed quote or an unbalanced bracket, " +
  "so it cannot be checked and needs the user's approval.",
  "The path is outside the project and no rule names it, so it needs the user's approval."] as const;
const BAD_JSON = "The arguments are not a valid JSON object, so the call cannot be checked; " +
  "send them again as a JSON object.";

export function checkPermission(toolName: string, args: string, rules: unknown, options: Options = {}): Verdict {
  const fields = options.fields ?? DEFAULT_FIELDS;
  const root = options.root ?? "";
  const deflt = options.default ?? "ask";
  if (!Object.hasOwn(RANK, deflt)) throw fail('the default must be "allow", "ask" or "deny", not "' + deflt + '"');

  // 1. Parse every rule, so a broken rule is reported even when this call does not need it.
  if (typeof rules !== "object" || rules === null || Array.isArray(rules)) {
    throw fail("rules must be an object with allow, ask and deny lists");
  }
  const lists = rules as { [list: string]: unknown };
  for (const key of Object.keys(lists)) {
    if (!Object.hasOwn(RANK, key)) throw fail('unknown rule list "' + key + '"; use allow, ask and deny');
  }
  const parsed: Rule[] = [];
  for (const decision of Object.keys(RANK)) {
    const list = Object.hasOwn(lists, decision) ? lists[decision] : [];
    if (!Array.isArray(list)) throw fail('the "' + decision + '" rules must be a list');
    for (const rule of list) parsed.push([decision, rule, ...parseRule(rule, fields, root)]);
  }

  // 2. Read the arguments. Some local models send "" for a tool without arguments.
  let values: unknown = null;
  try {
    values = JSON.parse(strip(args) ? args : "{}");
  } catch {
    values = null; // not JSON
  }
  if (typeof values !== "object" || values === null || Array.isArray(values)) {
    return { decision: "deny", rule: "", reason: BAD_JSON };
  }

  // 3. Turn the designated argument into the subjects: the separate commands, or one path.
  const [name, kind] = Object.hasOwn(fields, toolName) ? fields[toolName] : ["", ""];
  const value = (values as { [key: string]: unknown })[name];
  let subjects = [""]; // a tool with no designated argument has one subject; only bare rules match it
  let hidden = 0;
  if (kind === "shell" && typeof value === "string") {
    [subjects, hidden] = splitCommand(value);
  } else if (Object.hasOwn(fields, toolName)) {
    subjects = typeof value === "string" && strip(value) ? [normalisePath(value, root)] : [];
  }
  if (subjects.length === 0) {
    const reason = 'The call has no usable "' + name + '" argument, so it cannot be checked.';
    return { decision: "deny", rule: "", reason };
  }

  // 4. Each subject takes its strictest matching rule, else the default. The strictest subject decides.
  let worst: [number, string, string, string] = [-1, "", "", ""];
  const used: string[] = [];
  for (const subject of subjects) {
    let [decision, rule, best, named] = [deflt, "", -1, false];
    for (const [d, text, tool, pattern, anywhere] of parsed) {
      if (tool === toolName && (pattern === null || matches(pattern, subject, kind === "path", anywhere))) {
        named ||= pattern !== null;
        if (RANK[d] > best) [decision, rule, best] = [d, text, RANK[d]];
      }
    }
    // a bare rule or the default never allows a path outside the root
    if (kind === "path" && outside(subject) && !named) hidden = 5;
    const rank = decision === "allow" && !rule ? 1 : RANK[decision];
    if (rank > worst[0]) worst = [rank, decision, rule, subject];
    if (!used.includes(rule)) used.push(rule); // name each rule once
  }

  // 5. Never allow a hidden command or an outside path no rule names. Else say which rule or default decided.
  return explain(worst, used, kind, hidden);
}

// The verdict for the strictest subject, [rank, decision, rule, subject], with its reason in words.
function explain(worst: [number, string, string, string], used: string[], kind: string, hidden: number): Verdict {
  let [rank, decision, rule, subject] = worst;
  const command = kind === "shell" ? 'the command "' + subject + '"' : "";
  const shown = command ? " for " + command : "";
  let reason: string;
  if (rank <= 1 && hidden) {
    [decision, rule, reason] = ["ask", "", HIDDEN[hidden]];
  } else if (rank === 0) {
    [rule, reason] = [used.join(", "), "Allowed by " + used.map((u) => 'the rule "' + u + '"').join(" and ") + "."];
  } else if (!rule) {
    reason = "No rule matches " + (command || "this call") + ', so the default "' + decision + '" applies.';
  } else if (decision === "deny") {
    reason = 'Denied by the rule "' + rule + '"' + shown + ".";
  } else {
    reason = 'The rule "' + rule + "\" requires the user's approval" + shown + ".";
  }
  return { decision, rule, reason };
}

function fail(message: string): Error {
  return new Error("check_permission: " + message);
}

// Remove spaces, tabs and line breaks from both ends (and nothing else, unlike String.trim).
function strip(text: string): string {
  return text.replace(/^[ \t\r\n]+|[ \t\r\n]+$/g, "");
}

// `tool` or `tool(pattern)` -> [tool, pattern or null, anywhere]; anything else is an error.
function parseRule(rule: unknown, fields: Fields, root: string): [string, string | null, boolean] {
  if (typeof rule !== "string") throw fail("every rule must be a string");
  const bad = 'the rule "' + rule + '" ';
  const at = rule.indexOf("(");
  const tool = at < 0 ? rule : rule.slice(0, at);
  if (!/^[\w.-]+$/.test(tool)) {
    throw fail(bad + (at < 0 && rule.includes(")") ? "has unbalanced parentheses" : "has an invalid tool name"));
  }
  if (at < 0) return [tool, null, false];
  const pattern = rule.slice(at + 1, -1);
  if (!rule.endsWith(")") || pattern.split("(").length !== pattern.split(")").length) {
    throw fail(bad + "has unbalanced parentheses");
  }
  if (!strip(pattern)) throw fail(bad + "has an empty pattern");
  if (strip(pattern) !== pattern) throw fail(bad + "has a pattern that starts or ends with a space");
  if (!Object.hasOwn(fields, tool)) throw fail(bad + 'has a pattern, but "' + tool + '" has no designated argument');
  const kind = fields[tool][1];
  // A path pattern without "/" matches the file name at any depth, as in .gitignore.
  if (kind === "path") return [tool, normalisePath(pattern, root), !pattern.includes("/")];
  if (kind !== "shell") throw fail('the tool "' + tool + '" has an unknown kind "' + kind + '"');
  const [parts, hidden] = splitCommand(pattern);
  if (parts.length !== 1 || hidden >= 3) { // a pattern the splitter cuts in two could never match one command
    throw fail(bad + "must describe one command, without ; & | $( or backticks");
  }
  // Commands are matched without their leading assignments, so a pattern must be too.
  if (hidden === 2) throw fail(bad + "must not start with a NAME=value assignment");
  return [tool, parts[0], false]; // matched in the same form as commands: no quotes, single spaces
}

// Cut a command line into commands, each with its words joined by one space and its quotes and
// escaping backslashes removed, so r'm' and \rm read as rm. Returns [commands, hidden level as in HIDDEN].
function splitCommand(command: string): [string[], number] {
  const chars = Array.from(command);
  const commands = [[""]]; // the last word of the last command is the word being read
  const stack: string[] = []; // what closes each open quote, $( ( <( or backtick: ' " ) or `
  let hidden = 0;
  for (let i = 0; i < chars.length; i++) {
    const [c, after, top] = [chars[i], chars[i + 1] ?? "", stack[stack.length - 1] ?? ""];
    const words = commands[commands.length - 1];
    if (c === top) {
      stack.pop(); // the end of a quote, $( ( <( or a backtick
      if (c === ")" || c === "`") commands.push([""]);
    } else if (top === "'") {
      words[words.length - 1] += c;
    } else if (c === "\\") {
      words[words.length - 1] += after; // an escaped character is never an operator
      i += 1;
    } else if (c === "`" || ("$<>".includes(c) && after === "(")) {
      // $( ) and backticks run a command even inside double quotes; <( ) and >( ) run one too.
      hidden = Math.max(hidden, 3);
      stack.push(c === "`" ? c : ")");
      commands.push([""]);
      i += c === "`" ? 0 : 1;
    } else if (top === '"') {
      words[words.length - 1] += c;
    } else if (c === "'" || c === '"') {
      stack.push(c); // the start of a quote
    } else if ("<>".includes(c) || (c === "&" && after === ">")) {
      // > file, >> file, < file and &> file are redirections; 2>&1 only copies a descriptor.
      const copy = c !== "&" && after === "&" && /^[0-9]$/.test(chars[i + 2] ?? "");
      hidden = Math.max(hidden, copy ? 0 : 1);
      words[words.length - 1] += c;
      if (after === "&" || after === ">") { // so the & of 2>&1 or the > of &> is not read again
        words[words.length - 1] += after;
        i += 1;
      }
    } else if ("();&|\n".includes(c)) {
      // && || | |& ; & newline and subshell brackets all separate commands
      if (c === "(") stack.push(")");
      if (c === ")") hidden = 4; // a ")" with nothing open
      commands.push([""]);
    } else if (" \t\r".includes(c)) {
      words.push(""); // the end of a word
    } else {
      words[words.length - 1] += c;
    }
  }
  if (stack.length > 0) hidden = 4;
  const result: string[] = [];
  for (let words of commands) {
    words = words.filter((w) => w);
    let n = 0;
    while (n < words.length && /^[A-Za-z_][A-Za-z0-9_]*=/.test(words[n])) n += 1; // NAME=value is not the command
    if (n > 0 && n < words.length) [words, hidden] = [words.slice(n), Math.max(hidden, 2)];
    if (words.length > 0) result.push(words.join(" "));
  }
  return [result, hidden];
}

// Resolve . and .. by text alone.
function cleanPath(path: string): string {
  const absolute = path.startsWith("/");
  const stack: string[] = [];
  for (const segment of path.split("/")) {
    if (segment === ".." && stack.length > 0 && stack[stack.length - 1] !== "..") {
      stack.pop();
    } else if (segment !== "" && segment !== "." && (segment !== ".." || !absolute)) {
      stack.push(segment); // at the top of an absolute path, /.. is /
    }
  }
  return (absolute ? "/" : "") + stack.join("/") || ".";
}

// Clean the path, then make a path inside `root` relative to it.
function normalisePath(path: string, root: string): string {
  const result = cleanPath(path);
  if (root && result.startsWith("/")) {
    const prefix = cleanPath(root).replace(/\/+$/, "") + "/";
    if ((result + "/").startsWith(prefix)) return result.slice(prefix.length) || "."; // the root itself becomes "."
  }
  return result;
}

// The whole text must match. `*` is any characters; in a path it stops at "/", and `**` crosses "/".
// A normalised path outside the root: "..", or one that starts with "/" or "../".
function outside(path: string): boolean {
  return /^(\/|\.\.\/)/.test(path + "/");
}

function matches(pattern: string, text: string, path: boolean, anywhere: boolean): boolean {
  // A relative pattern never matches outside the root: a path that is "..", or starts with "/" or "../".
  if (path && outside(text) && !outside(pattern)) return false;
  if (anywhere) text = text.slice(text.lastIndexOf("/") + 1); // match the file name only
  const p = Array.from(pattern);
  const t = Array.from(text);
  let can = [true, ...t.map(() => false)]; // can[j]: the pattern so far matches the first j characters
  for (let i = 0; i < p.length; i++) {
    const c = p[i];
    const cross = c === "*" && (!path || p[i + 1] === "*");
    if (cross && path) i += 1;
    const next = [false, ...t.map(() => false)];
    for (let j = 0; j <= t.length; j++) {
      if (c === "*") next[j] = can[j] || (j > 0 && next[j - 1] && (cross || t[j - 1] !== "/"));
      else next[j] = j > 0 && can[j - 1] && t[j - 1] === c;
    }
    can = next;
  }
  return can[t.length];
}
