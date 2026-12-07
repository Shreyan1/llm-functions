// branch - copy a saved session up to a chosen message into a new session file.
//   const out = branch("session.jsonl", "try-b.jsonl", 6);   // keep messages 0 to 5, as loadSession numbers them
//   const messages = out.messages;                            // carry on in the branch with appendMessage
//   console.log(out.repairs);                                 // what loading the source had to repair
// Same JSON Lines format as session-resume. The source is only read; the target must not exist yet.
// Independent reference code. Not the source of any product.

import { closeSync, existsSync, openSync, readFileSync, writeSync } from "node:fs";

type ToolCall = { id: string; type: "function"; function: { name: string; arguments: string } };
type Message = { role: string; content: string; tool_calls?: ToolCall[]; tool_call_id?: string };
type Branched = { messages: Message[]; repairs: string[] };

const INTERRUPTED =
  "Interrupted: the program stopped before this tool call finished, " +
  "so whether it worked is unknown. Check before assuming it succeeded.";
const dropped = (id: unknown) => `Dropped a tool result (${id}) because no tool call asked for it.`;
const added = (id: string, name: string) =>
  `Added a result for the tool call ${id} (${name}), which had none, saying it was interrupted.`;
const isObject = (x: unknown) => typeof x === "object" && x !== null && !Array.isArray(x);

export function branch(source: string, target: string, keep: number): Branched {
  if (keep < 0) throw new Error("branch: keep must be 0 or more");
  // 1. Read the source and decode it (a cut multi-byte character harms only its own line).
  if (!existsSync(source)) throw new Error("branch: no transcript file at " + source);
  const lines = readFileSync(source, "utf8").split("\n");

  // 2. Replay the records as session-resume does. A compaction record replaces everything before it.
  let messages: Message[] = [];
  const repairs: string[] = [];
  for (const [i, text] of lines.entries()) {
    if (!/[^ \t\r]/.test(text)) continue;
    let record: { type?: unknown; message?: unknown; messages?: unknown } | null;
    try {
      record = JSON.parse(text);
    } catch {
      repairs.push(`Skipped line ${i + 1} because it is not valid JSON.`); // a torn write, or an edit
      continue;
    }
    if (isObject(record) && record?.type === "message" && isObject(record.message)) {
      messages.push(record.message as Message);
    } else if (isObject(record) && record?.type === "compaction" && Array.isArray(record.messages)) {
      messages = [...(record.messages as Message[])];
    } else {
      repairs.push(`Skipped line ${i + 1} because it is not a record this version understands.`);
    }
  }

  // 3. Pair tool calls with their results, so message numbers match what loadSession returns.
  messages = pairToolCalls(messages, repairs);

  // 4. Cut. A result only makes sense next to its call, so move back until the cut is not between them.
  if (keep > messages.length) {
    throw new Error(`branch: keep is ${keep} but the session has only ${messages.length} messages`);
  }
  let cut = keep;
  while (cut > 0 && cut < messages.length && messages[cut].role === "tool") cut -= 1;
  const kept = messages.slice(0, cut);

  // 5. Write one compaction record that also names the source. Flag "wx" refuses an existing file,
  //    and one write call means a crash leaves at most one torn line.
  const record = { type: "compaction", messages: kept, branch: { source, kept: cut } };
  let fd: number;
  try {
    fd = openSync(target, "wx");
  } catch (e) {
    if (e instanceof Error && "code" in e && e.code === "EEXIST") {
      throw new Error("branch: a file already exists at " + target);
    }
    throw e;
  }
  writeSync(fd, JSON.stringify(record) + "\n");
  closeSync(fd);
  return { messages: kept, repairs };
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
      repairs.push(added(id, call.function?.name ?? "unknown"));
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
