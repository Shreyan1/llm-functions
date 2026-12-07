// hooks - run the user's shell commands before or after a tool call, and turn what they report into a decision.
//
//   const hooks = [{ event: "PreToolUse", matcher: "shell", command: "sh .agent/no-push.sh", timeout: 10 }];
//   const verdict = await runHooks("PreToolUse", call.name, call.arguments, hooks, { cwd: "/home/me/project" });
//   // "block": do not run the tool, send verdict.reason back as its result
//
// Resolves to { decision: "continue" | "block", reason, context, notes, ran }. Throws Error. POSIX only.
// Independent reference code. Not the source of any product.

import { spawn } from "node:child_process";
import { statSync } from "node:fs";
import { constants } from "node:os";

type Hook = { event: string; matcher?: string; command: string; timeout?: number };
type Options = { cwd: string; result?: string; maxBytes?: number };
type Verdict = { decision: "continue" | "block"; reason: string; context: string; notes: string[]; ran: number };
type Kept = { chunks: Buffer[]; size: number; total: number };
type Output = [string, boolean]; // the text kept, and whether more arrived than was kept

const EVENTS = ["PreToolUse", "PostToolUse"] as const;
const MAX_HOOKS = 20; // each hook is a process on every tool call, so a longer list is surely a mistake
const DEFAULT_TIMEOUT = 60; // seconds
const MAX_TIMEOUT = 600;
const BLOCK_CODE = 2; // the exit code that blocks, as Claude Code, Codex CLI and Gemini CLI document it
const GRACE_MS = 1000; // how long to wait for the pipes to close once the hook has ended
const NO_REASON = "A {} hook blocked this and gave no reason.";
const CUT = "\n[... cut at {} bytes]";
const SHAPE = 'hook {} must be {"event": "PreToolUse" or "PostToolUse", "command": text, ' +
  '"matcher": text (optional), "timeout": 1 to 600 seconds (optional)}';

export async function runHooks(event: string, toolName: string, args: string, hooks: readonly unknown[],
  options: Options): Promise<Verdict> {
  const { cwd, result, maxBytes = 10000 } = options;
  // 1. Check the arguments and every hook, so a typo fails at once and not only when its tool comes up.
  if (!(EVENTS as readonly string[]).includes(event)) {
    throw new Error('run_hooks: event must be "PreToolUse" or "PostToolUse"');
  }
  if (event === "PostToolUse" && typeof result !== "string") {
    throw new Error("run_hooks: a PostToolUse event needs the tool's result as text");
  }
  if (!Number.isInteger(maxBytes) || maxBytes < 1) throw new Error("run_hooks: max_bytes must be at least 1");
  if (hooks.length > MAX_HOOKS) {
    throw new Error("run_hooks: at most " + MAX_HOOKS + " hooks are allowed, not " + hooks.length);
  }
  const checked = hooks.map((hook, i) => checkHook(i + 1, hook));
  if (!statSync(cwd, { throwIfNoEntry: false })?.isDirectory()) {
    throw new Error("run_hooks: the directory " + cwd + " does not exist");
  }

  // 2. The event as one JSON object, sent to every hook on its stdin.
  const data = Buffer.from(eventJson(event, toolName, args, result ?? ""), "utf8");

  // 3. Pick the hooks for this event whose matcher fits the tool, in list order.
  const contexts: string[] = [];
  const notes: string[] = [];
  let ran = 0;
  for (const [i, hook] of checked.entries()) {
    if (hook.event !== event || !matches(hook.matcher ?? "", toolName)) continue;
    ran += 1;
    // 4. Run each one with the event on stdin, a timeout, and its output capped.
    const timeout = hook.timeout ?? DEFAULT_TIMEOUT;
    const [code, out, err] = await runCommand(hook.command, data, cwd, timeout, maxBytes);
    // 5. Judge what it did. Exit code 2 or a JSON block ends the run; context is kept; failures are noted.
    const label = "hook " + (i + 1) + ' ("' + hook.command + '")';
    const [reason, context, note] = judge(event, label, timeout, code, out, err, maxBytes);
    if (context) contexts.push(context);
    if (note) notes.push(note);
    if (reason) return verdict("block", reason, contexts, notes, ran);
  }
  return verdict("continue", "", contexts, notes, ran);
}

function checkHook(number: number, hook: unknown): Hook {
  const h = (typeof hook === "object" && hook !== null && !Array.isArray(hook) ? hook : {}) as Record<string, unknown>;
  const ok = typeof h.event === "string" && (EVENTS as readonly string[]).includes(h.event)
    && typeof h.command === "string" && trimSpace(h.command) !== ""
    && (!("matcher" in h) || typeof h.matcher === "string");
  const timeout = ok ? ("timeout" in h ? h.timeout : DEFAULT_TIMEOUT) : 0;
  if (typeof timeout !== "number" || !Number.isInteger(timeout) || timeout < 1 || timeout > MAX_TIMEOUT) {
    throw new Error("run_hooks: " + SHAPE.replace("{}", String(number)));
  }
  return h as Hook;
}

function eventJson(event: string, toolName: string, args: string, result: string): string {
  // Arguments that form a JSON object go in as the model wrote them; anything else goes in as a string.
  const text = trimSpace(args) || "{}"; // some local models send "" for a tool without arguments
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    parsed = null;
  }
  const toolInput = isObject(parsed) ? text : JSON.stringify(args);
  const body = '{"hook_event_name":' + JSON.stringify(event) + ',"tool_name":' + JSON.stringify(toolName) +
    ',"tool_input":' + toolInput;
  return body + (event === "PostToolUse" ? ',"tool_response":' + JSON.stringify(result) : "") + "}";
}

function matches(matcher: string, toolName: string): boolean {
  // "" or "*" is every tool, "a|b" is either name, and a name ending in * matches by prefix, as in "mcp__*".
  if (matcher === "" || matcher === "*") return true;
  return matcher.split("|").some((name) => toolName === name
    || (name.endsWith("*") && toolName.startsWith(name.slice(0, -1))));
}

function judge(event: string, label: string, timeout: number, code: number | null, out: Output, err: Output,
  maxBytes: number): [string, string, string] {
  // [block reason, context, note] for one hook. Only exit code 2 or a "block" decision stops the tool.
  if (code === null) {
    return ["", "", label + " took longer than its " + timeout + "-second timeout and was stopped, so it was ignored."];
  }
  if (code < 0) return ["", "", label + " could not be started, so it was ignored."];
  const said = trimSpace(err[0] + (err[1] ? CUT.replace("{}", String(maxBytes)) : ""));
  if (code === BLOCK_CODE) return [said || NO_REASON.replace("{}", event), "", ""];
  if (code !== 0) {
    const extra = said ? " It said: " + said : "";
    return ["", "", label + " failed with exit code " + code + ", so it was ignored." + extra];
  }
  if (out[1]) return ["", "", label + " printed more than " + maxBytes + " bytes, so its output was ignored."];
  if (!trimSpace(out[0])) return ["", "", ""];
  let reply: unknown;
  try {
    reply = JSON.parse(out[0]);
  } catch {
    reply = null;
  }
  if (!isObject(reply)) {
    return ["", "", label + " printed something that is not a JSON object, so its output was ignored."];
  }
  const context = typeof reply.additionalContext === "string" ? trimSpace(reply.additionalContext) : "";
  const reason = typeof reply.reason === "string" ? trimSpace(reply.reason) : "";
  if (reply.decision === "block" || reply.decision === "deny") {
    return [reason || NO_REASON.replace("{}", event), context, ""];
  }
  if ("decision" in reply && reply.decision !== null) {
    return ["", context, label + ' gave a decision other than "block" or "deny", so the decision was ignored.'];
  }
  return ["", context, ""];
}

async function runCommand(command: string, data: Buffer, cwd: string, timeout: number,
  maxBytes: number): Promise<[number | null, Output, Output]> {
  // [exit code, stdout, stderr] of one hook. The code is null after a timeout and -1 if it could not start.
  const failed: [number, Output, Output] = [-1, ["", false], ["", false]];
  let child;
  try {
    child = spawn("/bin/sh", ["-c", command], { cwd, stdio: ["pipe", "pipe", "pipe"], detached: true });
  } catch {
    return failed; // a command with a NUL byte in it
  }
  child.on("error", () => undefined); // a failed start is reported through pid below
  const pid = child.pid;
  if (pid === undefined) return failed;
  const out: Kept = { chunks: [], size: 0, total: 0 };
  const err: Kept = { chunks: [], size: 0, total: 0 };
  child.stdout.on("data", (chunk: Buffer) => keep(out, chunk, maxBytes));
  child.stderr.on("data", (chunk: Buffer) => keep(err, chunk, maxBytes));
  const closed = Promise.all([new Promise((done) => child.stdout.on("close", done)),
    new Promise((done) => child.stderr.on("close", done))]);
  const exited = new Promise<number>((done) => {
    child.on("exit", (code, signal) => done(signal === null ? code ?? 0 : 128 + constants.signals[signal]));
  });
  child.stdin.on("error", () => undefined); // the hook ended without reading all of its input, which is allowed
  child.stdin.end(data);
  const timedOut = (await within(exited, timeout * 1000)) === null;
  stopGroup(pid); // the hook after a timeout, or whatever it left running in the background
  const code = await exited;
  if ((await within(closed, GRACE_MS)) === null) { // a process that left the group may hold a pipe open
    child.stdout.destroy();
    child.stderr.destroy();
  }
  return [timedOut ? null : code, asText(out, maxBytes), asText(err, maxBytes)];
}

function keep(kept: Kept, chunk: Buffer, maxBytes: number): void {
  // Keep the first maxBytes bytes. Read the rest too, so a hook that prints a lot is never stuck writing.
  const room = maxBytes - kept.size;
  if (room > 0) {
    kept.chunks.push(chunk.subarray(0, room));
    kept.size += Math.min(room, chunk.length);
  }
  kept.total += chunk.length;
}

function asText(kept: Kept, maxBytes: number): Output {
  const decoder = new TextDecoder("utf-8", { ignoreBOM: true }); // replaces bad bytes the way Python and Rust do
  return [decoder.decode(Buffer.concat(kept.chunks)), kept.total > maxBytes];
}

function within<T>(promise: Promise<T>, ms: number): Promise<T | null> {
  // The promise's value, or null after ms. The timer is cleared so it cannot keep Node running.
  let timer: NodeJS.Timeout | undefined;
  const late = new Promise<null>((done) => { timer = setTimeout(() => done(null), ms); });
  return Promise.race([promise, late]).finally(() => clearTimeout(timer));
}

function stopGroup(pid: number): void {
  try {
    process.kill(-pid, "SIGKILL"); // a negative id names the group (detached: true made it the shell's pid)
  } catch (e) {
    const code = (e as NodeJS.ErrnoException).code;
    if (code !== "ESRCH" && code !== "EPERM") throw e; // ESRCH, EPERM: nothing was left in the group
  }
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function trimSpace(text: string): string {
  return text.replace(/^[ \t\r\n]+|[ \t\r\n]+$/g, "");
}

function verdict(decision: "continue" | "block", reason: string, contexts: string[], notes: string[],
  ran: number): Verdict {
  return { decision, reason, context: contexts.join("\n"), notes, ran };
}
