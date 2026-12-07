// session_resume - save a conversation to a file as it happens, and load it back.
//   appendMessage("session.jsonl", { role: "user", content: "Hello" });   // after every new message
//   appendCompaction("session.jsonl", compactedMessages);                 // after compacting
//   const loaded = loadSession("session.jsonl");   // { messages: [...], repairs: ["...", ...] }
// The file is JSON Lines: one JSON object per line, only ever appended to. No model is called.
// Independent reference code. Not the source of any product.

import { closeSync, existsSync, fstatSync, openSync, readFileSync, readSync, writeSync } from "node:fs";

type ToolCall = { id: string; type: "function"; function: { name: string; arguments: string } };
type Message = { role: string; content: string; tool_calls?: ToolCall[]; tool_call_id?: string };
type Loaded = { messages: Message[]; repairs: string[] };

const INTERRUPTED =
  "Interrupted: the program stopped before this tool call finished, " +
  "so whether it worked is unknown. Check before assuming it succeeded.";
const dropped = (id: unknown) => `Dropped a tool result (${id}) because no tool call asked for it.`;
const isObject = (x: unknown) => typeof x === "object" && x !== null && !Array.isArray(x);

export function appendMessage(path: string, message: Message): void {
  if (!isObject(message)) throw new Error("session_resume: a message must be an object");
  appendRecord(path, { type: "message", message });
}

export function appendCompaction(path: string, messages: Message[]): void {
  if (!Array.isArray(messages)) throw new Error("session_resume: a compaction needs a list of messages");
  appendRecord(path, { type: "compaction", messages });
}

function appendRecord(path: string, record: unknown): void {
  // 1. If a crash cut the last write, the file ends without a newline: start a new line.
  //    The cut-off fragment stays in the file; loadSession skips it and says so.
  let line = JSON.stringify(record) + "\n";
  const fd = openSync(path, "a+");
  const size = fstatSync(fd).size;
  const lastByte = Buffer.alloc(1);
  if (size > 0 && readSync(fd, lastByte, 0, 1, size - 1) === 1 && lastByte[0] !== 0x0a) line = "\n" + line;
  // 2. One write call, so a crash can only damage this last line.
  writeSync(fd, line);
  closeSync(fd);
}

export function loadSession(path: string): Loaded {
  // 1. Read and decode (a cut multi-byte character harms only its own line).
  if (!existsSync(path)) throw new Error("session_resume: no transcript file at " + path);
  const lines = readFileSync(path, "utf8").split("\n");
  const rows: [number, string][] = [];
  lines.forEach((text, i) => {
    if (/[^ \t\r]/.test(text)) rows.push([i + 1, text]);
  });

  // 2. Replay the records. A compaction record replaces everything before it.
  let messages: Message[] = [];
  const repairs: string[] = [];
  for (const [n, text] of rows) {
    let record: { type?: unknown; message?: unknown; messages?: unknown } | null;
    try {
      record = JSON.parse(text);
    } catch {
      repairs.push(`Skipped line ${n} because it is not valid JSON.`); // a torn write, or an edit
      continue;
    }
    if (isObject(record) && record?.type === "message" && isObject(record.message)) {
      messages.push(record.message as Message);
    } else if (isObject(record) && record?.type === "compaction" && Array.isArray(record.messages)) {
      messages = [...(record.messages as Message[])];
    } else {
      repairs.push(`Skipped line ${n} because it is not a record this version understands.`);
    }
  }

  // 3. Pair tool calls with their results.
  return { messages: pairToolCalls(messages, repairs), repairs };
}

function pairToolCalls(messages: Message[], repairs: string[]): Message[] {
  // One pass; the final null flushes the last calls.
  const out: Message[] = [];
  let pending = new Map<string, ToolCall>();
  for (const m of [...messages, null]) {
    if (m !== null && m.role === "tool") {
      const id = m.tool_call_id as string;
      if (pending.delete(id)) out.push(m);
      else repairs.push(dropped(id));
      continue;
    }
    // A call still waiting means the program stopped mid-tool: say so, so the
    // model does not assume it worked.
    for (const [id, call] of pending) {
      const name = call.function?.name ?? "unknown";
      repairs.push(`Added a result for the tool call ${id} (${name}), which had none, saying it was interrupted.`);
      out.push({ role: "tool", tool_call_id: id, content: INTERRUPTED });
    }
    pending = new Map();
    if (m === null) break;
    out.push(m);
    if (m.role === "assistant") {
      // a repeated id counts once
      for (const call of m.tool_calls ?? []) if (!pending.has(call.id)) pending.set(call.id, call);
    }
  }
  return out;
}
