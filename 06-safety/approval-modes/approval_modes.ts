// approval_modes - combine the session's approval mode with a rule verdict: run, ask the user, or refuse.
//
//   const verdict = checkPermission(call.name, call.arguments, rules, { root });   // 06-safety/permission-rules
//   const outcome = applyMode("accept_edits", call.name, call.arguments, verdict, { root });
//   // outcome.decision is "run", "ask" or "refuse", and outcome.reason is one sentence
//
// Modes: default, accept_edits, read_only, full_auto. Returns { decision, by, reason }.
// Independent reference code. Not the source of any product.

type Verdict = { decision: string; rule: string; reason: string };
type Outcome = { decision: string; by: string; reason: string };
type Kinds = { readonly [tool: string]: readonly [string, string] };
type Options = { kinds?: Kinds; hardDeny?: readonly string[]; root?: string };

const MODES = ["default", "accept_edits", "read_only", "full_auto"] as const;
// tool name -> [kind, the argument that holds the command or path]. Tools not in the table are kind "other".
const DEFAULT_KINDS: Kinds = { shell: ["shell", "command"], bash: ["shell", "command"], read_file: ["read", "path"],
  list_files: ["read", "path"], write_file: ["edit", "path"], edit_file: ["edit", "path"] } as const;
// Refused in every mode, even when a rule allows them. A command matches an entry when its first word is the
// entry's first word and every other word of the entry appears in it, in any order.
const HARD_DENY = ["rm -rf /", "rm -fr /", "rm -rf ~", "rm -fr ~", "rm -rf $HOME", "sudo", "su", "shutdown", "reboot",
  "git push --force", "git push -f", "git reset --hard"] as const;
const OPEN = "The rules do not settle this call, ";
const BAD_JSON = "The arguments are not a valid JSON object, so the call cannot be checked; " +
  "send them again as a JSON object.";
const READ_ONLY = "The session is in read_only mode, which runs only tools that read, " +
  "so describe what you would do instead.";
const RUN_FULL_AUTO = OPEN + "so full_auto mode runs it without asking.";
const RUN_READ = OPEN + "and reading inside the project runs without asking.";
const RUN_EDIT = OPEN + "so accept_edits mode runs this edit inside the project without asking.";
const ASK_READ = "The path is outside the project and no rule covers it, so reading it needs the user's approval.";
const ASK_EDIT = "The file is outside the project, and accept_edits mode runs edits only inside it, " +
  "so this needs the user's approval.";
const ASK_ACCEPT_EDITS = OPEN + "and accept_edits mode runs only edits inside the project without asking, " +
  "so this needs the user's approval.";
const ASK_DEFAULT = OPEN + "so default mode asks the user before it runs.";

export function applyMode(mode: string, toolName: string, args: string, verdict: unknown,
  options: Options = {}): Outcome {
  const kinds = options.kinds ?? DEFAULT_KINDS;
  const hardDeny = options.hardDeny ?? HARD_DENY;
  const root = options.root ?? "";
  // 1. Check the inputs, so a typo in a mode name never quietly means another mode.
  if (!(MODES as readonly string[]).includes(mode)) {
    throw fail('unknown mode "' + mode + '"; use default, accept_edits, read_only or full_auto');
  }
  const v = (typeof verdict === "object" && verdict !== null ? verdict : {}) as { [key: string]: unknown };
  if (typeof v.decision !== "string" || !["allow", "ask", "deny"].includes(v.decision)
    || typeof v.rule !== "string" || typeof v.reason !== "string") {
    throw fail('the verdict must be a check_permission result, with a decision of "allow", "ask" or "deny"');
  }
  const checked = v as Verdict;
  const entries = readHardDeny(hardDeny);
  const pair: unknown = Object.hasOwn(kinds, toolName) ? kinds[toolName] : ["other", ""];
  if (!Array.isArray(pair) || pair.length !== 2 || typeof pair[1] !== "string"
    || !["read", "edit", "shell", "other"].includes(pair[0])) {
    throw fail('the kind of "' + toolName + '" must be [kind, argument], with kind read, edit, shell or other');
  }
  const [kind, name] = pair as [string, string];

  // 2. A deny from the rules is final, because no mode loosens a deny. Then read the arguments.
  if (checked.decision === "deny") return outcome("refuse", "rules", checked.reason);
  let values: unknown = null;
  try { // some local models send "" for a tool without arguments
    values = JSON.parse(args.replace(/^[ \t\r\n]+|[ \t\r\n]+$/g, "") ? args : "{}");
  } catch {
    values = null; // not JSON
  }
  if (typeof values !== "object" || values === null || Array.isArray(values)) {
    return outcome("refuse", "rules", BAD_JSON);
  }
  const value = Object.hasOwn(values, name) ? (values as { [key: string]: unknown })[name] : undefined;

  // 3. The hard-deny list applies in every mode and beats any allow rule.
  if (kind === "shell" && typeof value === "string") {
    for (const command of splitCommand(value)) {
      const present = new Set(command.slice(1));
      for (const [entry, words] of entries) {
        if (command[0] === words[0] && words.slice(1).every((word) => present.has(word))) {
          const reason = 'The command matches the hard-deny entry "' + entry + '", which no rule or mode can allow.';
          return outcome("refuse", "hard_deny", reason);
        }
      }
    }
  }

  // 4. Read-only mode refuses everything that is not a read, whatever the rules allow.
  if (mode === "read_only" && kind !== "read") return outcome("refuse", "mode", READ_ONLY);

  // 5. A rule that decided, or an allow, stands. The mode only settles what the rules left open.
  if (checked.rule || checked.decision === "allow") {
    return outcome(checked.decision === "allow" ? "run" : "ask", "rules", checked.reason);
  }

  // 6. The mode decides. Full auto runs it, reads inside the project run, accept_edits runs edits inside it.
  const inside = typeof value === "string" && isInside(value, root);
  if (mode === "full_auto") return outcome("run", "mode", RUN_FULL_AUTO);
  if (kind === "read") return inside ? outcome("run", "mode", RUN_READ) : outcome("ask", "mode", ASK_READ);
  if (mode === "accept_edits" && kind === "edit") {
    return inside ? outcome("run", "mode", RUN_EDIT) : outcome("ask", "mode", ASK_EDIT);
  }
  return outcome("ask", "mode", mode === "accept_edits" ? ASK_ACCEPT_EDITS : ASK_DEFAULT);
}

function readHardDeny(hardDeny: unknown): [string, string[]][] {
  // Each entry with its words, [entry, words]. An entry must be exactly one command.
  if (!Array.isArray(hardDeny)) throw fail("hard_deny must be a list of commands");
  const entries: [string, string[]][] = [];
  for (const entry of hardDeny) {
    const commands = typeof entry === "string" ? splitCommand(entry) : [];
    if (commands.length !== 1) {
      throw fail('every hard_deny entry must be one command, such as "sudo", not ' + JSON.stringify(entry));
    }
    entries.push([entry, commands[0]]);
  }
  return entries;
}

function outcome(decision: string, by: string, reason: string): Outcome {
  return { decision, by, reason };
}

function fail(message: string): Error {
  return new Error("apply_mode: " + message);
}

function splitCommand(command: string): string[][] {
  // Commands as lists of words, cut at ; & | ( ) ` and newlines, with quotes and backslashes dropped
  // (so r'm' reads as rm). Leading NAME=value words are dropped, and "~/" or "/*" read as "~" or "/".
  const commands: string[][] = [];
  let words: string[] = [];
  let word = "";
  for (const c of Array.from(command + "\n")) {
    if ("'\"\\".includes(c)) continue;
    if (" \t\r;&|()`\n".includes(c) && word) {
      word = word.endsWith("/*") ? word.slice(0, -1) : word;
      words.push(word.length > 1 && word.endsWith("/") ? word.slice(0, -1) : word);
      word = "";
    }
    if (";&|()`\n".includes(c)) {
      let n = 0;
      while (n < words.length && /^[A-Za-z_][A-Za-z0-9_]*=/.test(words[n])) {
        n += 1; // FOO=1 sudo x still runs sudo
      }
      if (words.length > n) commands.push(words.slice(n));
      words = [];
    } else if (!" \t\r".includes(c)) {
      word += c;
    }
  }
  return commands;
}

function segments(path: string): string[] {
  // The path's segments after resolving . and .. by text alone. At the top of an absolute path, /.. is /.
  const absolute = path.startsWith("/");
  const stack: string[] = [];
  for (const segment of path.split("/")) {
    if (segment === ".." && stack.length > 0 && stack[stack.length - 1] !== "..") {
      stack.pop();
    } else if (segment !== "" && segment !== "." && (segment !== ".." || !absolute)) {
      stack.push(segment);
    }
  }
  return stack;
}

function isInside(path: string, root: string): boolean {
  // A relative path that does not climb out, or an absolute path under an absolute root.
  if (!path.replace(/[ \t\r\n]/g, "")) return false;
  const stack = segments(path);
  if (!path.startsWith("/")) return stack.length === 0 || stack[0] !== "..";
  const top = segments(root);
  return root.startsWith("/") && top.length > 0 && top.every((segment, i) => stack[i] === segment);
}
