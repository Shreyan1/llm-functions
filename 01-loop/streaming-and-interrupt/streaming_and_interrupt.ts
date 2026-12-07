// streaming_and_interrupt - read a streamed chat reply piece by piece, show it live, stop it on request.
//
//   const response = await fetch(url, { method: "POST", headers, body });   // a body with "stream": true
//   const reply = await readStream(response.body.getReader(), { onText: show, shouldStop: () => stopped });
//   console.log(reply.finish_reason);                                       // "interrupted" if shouldStop fired
//
// reader: read() -> {done, value}, cancel() ends the stream. onText(kind, text) with kind "content" or
// "reasoning". Returns {message, usage, finish_reason, reasoning}, the client's reply shape.
// Independent reference code. Not the source of any product.

type ToolCall = { id: string; type: "function"; function: { name: string; arguments: string } };
type Message = { role: string; content: string; tool_calls?: ToolCall[] };
type Usage = { prompt_tokens: number; completion_tokens: number };
type Reply = { message: Message; usage: Usage | null; finish_reason: string; reasoning: string };
type Call = { id: string; name: string; arguments: string };
type State = {
  content: string; reasoning: string; calls: Call[]; index: Map<number, number>;
  finish: string | null; usage: Usage | null; events: number;
};
type OnText = (kind: "content" | "reasoning", text: string) => void;
type Json = any; // rule: allow R8 because server data is untrusted JSON, checked field by field
export type StreamReader = { read(): Promise<{ done: boolean; value?: Uint8Array }>; cancel(): Promise<void> };
export type StreamOptions = { onText?: OnText; shouldStop?: () => boolean; maxBytes?: number; maxChunks?: number };

const NO_EVENTS = "read_stream: no server-sent events arrived, so the server may not support streaming";
const ENDED_EARLY = "read_stream: the stream ended before the reply was finished";

export async function readStream(reader: StreamReader, options: StreamOptions = {}): Promise<Reply> {
  const { onText = null, shouldStop = null, maxBytes = 10_000_000, maxChunks = 100_000 } = options;
  if (maxBytes < 1) throw new Error("read_stream: max_bytes must be 1 or more");
  if (maxChunks < 1) throw new Error("read_stream: max_chunks must be 1 or more");
  const state: State = {
    content: "", reasoning: "", calls: [], index: new Map(), finish: null, usage: null, events: 0,
  };
  let interrupted: boolean;
  try {
    interrupted = await collect(reader, state, onText, shouldStop, maxBytes, maxChunks);
  } finally {
    await reader.cancel(); // 6. Close on every way out, so the server stops generating for a reader who left
  }
  return buildReply(state, interrupted);
}

// Reads until [DONE], the end of the stream or a stop request. Returns true when stopped.
async function collect(reader: StreamReader, state: State, onText: OnText | null,
  shouldStop: (() => boolean) | null, maxBytes: number, maxChunks: number): Promise<boolean> {
  const decoder = new TextDecoder(); // keeps a character split between chunks until its last byte arrives
  let pending = "";
  let total = 0;
  for (let n = 0; n < maxChunks; n++) {
    // 1. Read one chunk, then check for a stop request before using it.
    const chunk = await reader.read();
    if (shouldStop !== null && shouldStop()) return true;
    const bytes = chunk.done || !chunk.value ? new Uint8Array(0) : chunk.value;
    total += bytes.length;
    if (total > maxBytes) throw new Error("read_stream: the stream passed the limit of " + maxBytes + " bytes");

    // 2. Cut out complete lines; a piece without its newline waits for the next chunk.
    const text = bytes.length > 0 ? decoder.decode(bytes, { stream: true }) : decoder.decode() + "\n";
    pending += text; // the end of the stream also ends a last line
    if (!text.includes("\n")) continue;
    const lines = pending.split("\n");
    pending = lines.pop() ?? "";
    for (const line of lines) {
      if (handleLine(line.endsWith("\r") ? line.slice(0, -1) : line, state, onText)) return false;
    }

    // 5. The stream ended without [DONE]: complete only if a finish_reason arrived.
    if (bytes.length === 0) {
      if (state.finish === null) throw new Error(state.events > 0 ? ENDED_EARLY : NO_EVENTS);
      return false;
    }
  }
  throw new Error("read_stream: the stream passed the limit of " + maxChunks + " chunks");
}

// One line of the event stream. Returns true at [DONE].
function handleLine(line: string, state: State, onText: OnText | null): boolean {
  // 3. Only data lines matter: blank lines, ": ping" comments and other fields carry no reply.
  if (!line.startsWith("data:")) return false;
  const payload = line.slice(5).trim();
  if (payload === "[DONE]") return true;
  let event: Json;
  try {
    event = JSON.parse(payload);
  } catch {
    return false; // not JSON, such as a stray keep-alive word: skip it
  }
  if (!isObject(event)) return false;
  state.events++;

  // An error object sent mid-stream ends the read with the server's own message.
  const error = event.error;
  if (error !== undefined && error !== null) {
    let message = isObject(error) ? error.message : error;
    if (typeof message !== "string") message = JSON.stringify(error);
    throw new Error("read_stream: the server sent an error: " + Array.from(message).slice(0, 500).join(""));
  }

  // 4. Merge the event: usage, finish_reason, text pieces (shown live), tool-call pieces.
  const usage = event.usage;
  if (isObject(usage) && Number.isInteger(usage.prompt_tokens)) {
    const completion = Number.isInteger(usage.completion_tokens) ? usage.completion_tokens : 0;
    state.usage = { prompt_tokens: usage.prompt_tokens, completion_tokens: completion };
  }
  const choices = event.choices;
  if (!Array.isArray(choices) || choices.length === 0 || !isObject(choices[0])) return false; // usage-only chunk
  const finish = choices[0].finish_reason;
  if (typeof finish === "string" && finish) state.finish = finish;
  const delta = isObject(choices[0].delta) ? choices[0].delta : {};
  let thinking = delta.reasoning_content; // llama.cpp and DeepSeek; newer vLLM says "reasoning"
  if (typeof thinking !== "string" || !thinking) thinking = delta.reasoning;
  for (const [kind, text] of [["reasoning", thinking], ["content", delta.content]] as const) {
    if (typeof text === "string" && text) {
      state[kind] += text;
      if (onText !== null) onText(kind, text);
    }
  }
  const calls = Array.isArray(delta.tool_calls) ? delta.tool_calls : [];
  for (const call of calls) {
    if (isObject(call)) mergeCall(call, state);
  }
  return false;
}

// A tool call arrives in pieces: id and name once, arguments a few characters at a time.
function mergeCall(call: Json, state: State): void {
  const calls = state.calls;
  const index = call.index;
  const fn = isObject(call.function) ? call.function : {};
  const callId = typeof call.id === "string" ? call.id : "";
  let position: number;
  if (Number.isInteger(index)) {
    position = state.index.get(index) ?? calls.length;
    state.index.set(index, position);
  } else { // some servers leave out index: a piece with an id starts a call, one without continues the last
    position = callId || calls.length === 0 ? calls.length : calls.length - 1;
  }
  if (position === calls.length) calls.push({ id: "", name: "", arguments: "" });
  const entry = calls[position];
  entry.id = entry.id || callId; // some servers repeat id and name, so keep the first
  entry.name = entry.name || (typeof fn.name === "string" ? fn.name : "");
  const args = fn.arguments;
  if (typeof args === "string") entry.arguments += args;
  else if (args !== undefined && args !== null) entry.arguments += JSON.stringify(args); // sent whole, as an object
}

// 7. The reply in the client's shape. A stopped reply keeps its text and drops every tool call.
function buildReply(state: State, interrupted: boolean): Reply {
  const message: Message = { role: "assistant", content: state.content };
  if (interrupted) { // the last call may be cut off, and the user asked for nothing more to run
    return { message, usage: state.usage, finish_reason: "interrupted", reasoning: state.reasoning };
  }
  let finish = state.finish ?? "stop";
  const toolCalls: ToolCall[] = state.calls.map((c, n) => ({
    id: c.id || "call_" + (n + 1), type: "function", function: { name: c.name, arguments: c.arguments || "{}" },
  }));
  if (toolCalls.length > 0) {
    message.tool_calls = toolCalls;
    if (finish !== "length") finish = "tool_calls"; // some servers say "stop" after a call
  }
  return { message, usage: state.usage, finish_reason: finish, reasoning: state.reasoning };
}

function isObject(value: Json): boolean {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
