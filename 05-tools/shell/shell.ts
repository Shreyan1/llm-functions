// shell - run one shell command for the model, with a timeout and capped output: a tool definition and its handler.
//
//   const reply = await llm(messages, [shellTool()]);                // the definition the model reads
//   await shell("pytest -q", { cwd: "/my/project" });                // -> "Exit code 1.\nOutput:\n..."
//   await shell("npm run dev", { cwd: "/my/project", timeout: 5 });  // -> "Timed out after 5 seconds, ..."
//
// Resolves to a short text for the model: how the command ended, then its output. Throws Error. No model calls.
// Independent reference code. Not the source of any product.

import { spawn } from "node:child_process";
import { statSync } from "node:fs";
import { constants } from "node:os";

type Tool = { type: "function"; function: { name: string; description?: string; parameters?: unknown } };
type ShellOptions = { cwd: string; timeout?: number; maxBytes?: number; shellPath?: string };
type Kept = { head: Buffer[]; headSize: number; tail: Buffer; total: number };

export function shellTool(): Tool {
  return {
    type: "function",
    function: {
      name: "shell",
      description:
        "Run a shell command in the project directory and get back its exit code and its output, " +
        "with stdout and stderr together. Each call starts a new shell, so cd and variables do not " +
        "carry over to the next call. The command gets no input, so anything that waits for typing " +
        "ends at once. It is stopped at the timeout, together with every process it started, and " +
        "anything it leaves running in the background is stopped when it ends, so do not start " +
        "servers or watch modes. Long output is cut in the middle.",
      parameters: {
        type: "object",
        properties: {
          command: { type: "string", description: "The command to run, as you would type it." },
          timeout: {
            type: "integer", description: "Seconds to wait before stopping it, at most 600. Leave out for 120.",
          },
        },
        required: ["command"],
      },
    },
  };
}

export const DEFAULT_TIMEOUT = 120; // seconds, when the model asks for none
const MAX_TIMEOUT = 600; // seconds; a longer request is cut to this, since small models often send milliseconds
const DEFAULT_MAX_BYTES = 10000; // about 2,500 tokens of output, a sixth of a 16,000-token window
const GRACE_MS = 1000; // how long to wait for the pipe to close once the shell has ended
// /bin/sh points stderr at stdout, then becomes the chosen shell, so both reach one pipe in the order written.
const MERGE = 'exec "$0" -c "$1" 2>&1';
const SIGNALS = [[1, "SIGHUP"], [2, "SIGINT"], [3, "SIGQUIT"], [6, "SIGABRT"], [9, "SIGKILL"],
  [11, "SIGSEGV"], [13, "SIGPIPE"], [14, "SIGALRM"], [15, "SIGTERM"]] as const; // same numbers on Linux and macOS
const TIMED_OUT = "Timed out after {}, so the command and every process it started were stopped. If it needs more " +
  "time, run it again with a larger timeout. Servers and watch modes never end, so do not run them here.";
const LEFT_RUNNING = " Processes it left running in the background were stopped.";
const CUT = "\n[... {} bytes not shown. To see them, send the output to a file and search it ...]\n";

export async function shell(command: string, options: ShellOptions): Promise<string> {
  const { cwd, timeout = DEFAULT_TIMEOUT, maxBytes = DEFAULT_MAX_BYTES, shellPath = "bash" } = options;
  // 1. Check the arguments. The model chose command and timeout, so the errors are written for it.
  if (typeof command !== "string" || command.trim() === "") throw new Error("shell: the command is empty.");
  if (!Number.isInteger(timeout) || timeout < 1) {
    throw new Error("shell: timeout must be a whole number of seconds, at least 1.");
  }
  if (!Number.isInteger(maxBytes) || maxBytes < 1) throw new Error("shell: max_bytes must be at least 1.");
  if (!statSync(cwd, { throwIfNoEntry: false })?.isDirectory()) {
    throw new Error("shell: the working directory " + cwd + " does not exist.");
  }
  const seconds = Math.min(timeout, MAX_TIMEOUT);

  // 2. Start the shell in a new process group, with empty input and stderr merged into stdout.
  const child = spawn("/bin/sh", ["-c", MERGE, shellPath, command], { cwd, stdio: ["ignore", "pipe", "ignore"],
    detached: true });
  const pid = child.pid;
  if (pid === undefined) throw new Error("shell: could not start /bin/sh.");
  const kept: Kept = { head: [], headSize: 0, tail: Buffer.alloc(0), total: 0 };
  child.stdout.on("data", (chunk: Buffer) => keep(kept, chunk, maxBytes));
  const closed = new Promise<boolean>((done) => child.stdout.on("close", () => done(true)));
  const exited = new Promise<[number | null, NodeJS.Signals | null]>((done) => {
    child.on("exit", (code, signal) => done([code, signal]));
  });

  // 3. Wait until the timeout. Then stop the whole group, not only the shell.
  let timedOut = false;
  let leftRunning = false;
  let status = await within(exited, seconds * 1000);
  if (status === null) {
    timedOut = killGroup(pid);
    status = await exited;
  }

  // 4. Stop whatever the command left running in its group, such as `server &`.
  if (!timedOut) leftRunning = killGroup(pid);

  // 5. Wait briefly for the pipe to close. A process that left the group may hold it open.
  if ((await within(closed, GRACE_MS)) === null) child.stdout.destroy();

  // 6. Say how it ended, then the output with its middle cut out if it was too long.
  const [code, signal] = status; // signal is set when a signal ended the shell
  const result = ending(timedOut, seconds, signal === null ? null : constants.signals[signal], code ?? 0) +
    (leftRunning ? LEFT_RUNNING : "");
  const decoder = new TextDecoder(); // replaces bad bytes the way Python and Rust do
  let text = decoder.decode(Buffer.concat(kept.head));
  const omitted = kept.total - kept.headSize - kept.tail.length;
  if (omitted > 0) text += CUT.replace("{}", String(omitted));
  text = (text + decoder.decode(kept.tail)).replace(/[\r\n]+$/, "");
  return result + (text ? "\nOutput:\n" + text : "\nNo output.");
}

function keep(kept: Kept, chunk: Buffer, maxBytes: number): void {
  // Keep the first half of maxBytes and a rolling window of the last half, so memory stays bounded.
  const headCap = Math.floor(maxBytes / 2);
  const tailCap = maxBytes - headCap;
  const room = headCap - kept.headSize;
  if (room > 0) kept.head.push(chunk.subarray(0, room));
  kept.headSize += Math.min(room, chunk.length);
  const tail = Buffer.concat([kept.tail, chunk.subarray(room)]);
  kept.tail = tail.subarray(Math.max(0, tail.length - tailCap));
  kept.total += chunk.length;
}

function within<T>(promise: Promise<T>, ms: number): Promise<T | null> {
  // The promise's value, or null after ms. The timer is cleared so it cannot keep Node running.
  let timer: NodeJS.Timeout | undefined;
  const late = new Promise<null>((done) => { timer = setTimeout(() => done(null), ms); });
  return Promise.race([promise, late]).finally(() => clearTimeout(timer));
}

function killGroup(pid: number): boolean {
  // True if any process was still in the group. The group id is the shell's pid (detached: true).
  try {
    process.kill(-pid, "SIGKILL");
    return true;
  } catch (e) {
    const code = (e as NodeJS.ErrnoException).code;
    if (code === "ESRCH" || code === "EPERM") return false;
    throw e;
  }
}

function signalText(number: number): string {
  const name = SIGNALS.find(([n]) => n === number)?.[1];
  return "signal " + number + (name ? " (" + name + ")" : "");
}

function ending(timedOut: boolean, seconds: number, signalNumber: number | null, code: number): string {
  if (timedOut) return TIMED_OUT.replace("{}", seconds === 1 ? "1 second" : seconds + " seconds");
  if (signalNumber !== null) return "Killed by " + signalText(signalNumber) + ".";
  if (code === 126) return "Exit code 126, which usually means a file was not executable.";
  if (code === 127) return "Exit code 127, which usually means the command was not found.";
  if (code > 128 && code <= 192) {
    return "Exit code " + code + ", which usually means it was killed by " + signalText(code - 128) + ".";
  }
  return "Exit code " + code + ".";
}
