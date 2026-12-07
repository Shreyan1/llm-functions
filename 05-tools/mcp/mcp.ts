// mcp - a minimal Model Context Protocol client over stdio, so an agent can use the tools of any MCP server.
//
//   const session = await mcpConnect("files", ["npx", "-y", "@modelcontextprotocol/server-filesystem", "/my/project"]);
//   const reply = await llm(messages, session.tools);           // tools named mcp__files__read_file and so on
//   const text = await mcpCall(session, call.function.name, call.function.arguments);
//   await mcpClose(session);                                     // -> "exited", "terminated" or "killed"
//
// mcpConnect resolves to a session; mcpCall resolves to text for the model. Throws Error. No model calls.
// Independent reference code. Not the source of any product.

import { spawn } from "node:child_process";
import type { ChildProcessWithoutNullStreams } from "node:child_process";

type Json = Record<string, unknown>;
type Tool = { type: "function"; function: { name: string; description: string; parameters: Json } };
type Line = Buffer | null | typeof TOO_LONG; // null marks the end of the output
type ConnectOptions = { env?: Record<string, string>; timeout?: number; maxLineBytes?: number };
export type McpSession = {
  name: string; version: string; tools: Tool[]; skipped: string[]; names: Map<string, string>;
  child: ChildProcessWithoutNullStreams; pid: number; exited: Promise<boolean>; stderrClosed: Promise<boolean>;
  lines: Line[]; wake: (() => void) | null; partial: Buffer; tooLong: boolean;
  stderr: Buffer; nextId: number; timeout: number; maxLineBytes: number; modern: boolean; stopped: boolean;
};

const PROTOCOL = "2026-07-28"; // the current spec: no handshake, every request carries its version in _meta
const LEGACY = "2025-11-25"; // the newest version that starts with an initialize handshake
const LEGACY_OK = ["2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"] as const; // the tools part is the same
const CLIENT = "llm-functions-mcp";
const DEFAULT_TIMEOUT = 60; // seconds per request
const PROBE_SECONDS = 5; // an older server may never answer server/discover
const GRACE_MS = 2000; // to wait at each step of shutdown, and for stderr to close
const MAX_LINE_BYTES = 1048576; // one message; a longer line is dropped
const MAX_PAGES = 20; // of tools/list
const MAX_NAME = 64; // the longest function name OpenAI-style APIs accept
const MAX_DESCRIPTION = 2000; // characters of a tool description
const STDERR_BYTES = 2000; // the end of the server's stderr, kept for error messages
const QUEUE_LINES = 16; // lines read ahead; reading pauses when the queue is full
const STOPPED = "mcp: server {} has stopped, so its tools cannot be used.";
const TOO_LONG = "too long"; // put in the line queue in place of a dropped line
const STEPS = [["exited", null], ["terminated", "SIGTERM"], ["killed", "SIGKILL"]] as const;

export async function mcpConnect(name: string, command: string[], options: ConnectOptions = {}): Promise<McpSession> {
  const { env, timeout = DEFAULT_TIMEOUT, maxLineBytes = MAX_LINE_BYTES } = options;
  // 1. Check the arguments.
  if (typeof name !== "string" || name.trim() === "") throw new Error("mcp: the server name is empty.");
  if (!Array.isArray(command) || command.length === 0 || !command.every((c) => typeof c === "string" && c !== "")) {
    throw new Error("mcp: the command must be a list of strings, the program first.");
  }
  if (!Number.isInteger(timeout) || timeout < 1) {
    throw new Error("mcp: timeout must be a whole number of seconds, at least 1.");
  }
  if (!Number.isInteger(maxLineBytes) || maxLineBytes < 1) throw new Error("mcp: max_line_bytes must be at least 1.");

  // 2. Start the server in its own process group, never through a shell, and read both outputs as they come.
  // env adds to the inherited environment, since servers often need PATH and HOME as well as a key.
  const child = spawn(command[0], command.slice(1), { detached: true, env: { ...process.env, ...env } });
  child.on("error", () => child.stdin.destroy()); // the program could not be started: pid is unset, see below
  if (child.pid === undefined) throw new Error("mcp: could not start server " + name + " with " + command[0] + ".");
  const s: McpSession = { name, version: "", tools: [], skipped: [], names: new Map(), child, pid: child.pid,
    exited: new Promise((done) => child.on("exit", () => done(true))),
    stderrClosed: new Promise((done) => child.stderr.on("close", () => done(true))),
    lines: [], wake: null, partial: Buffer.alloc(0), tooLong: false, stderr: Buffer.alloc(0), nextId: 0,
    timeout, maxLineBytes, modern: true, stopped: false };
  child.stdin.on("error", () => s.wake?.()); // a server that has gone: the end of its output says so
  child.stdout.on("data", (chunk: Buffer) => takeLines(s, chunk));
  child.stdout.on("end", () => { // a last line without a newline still counts, then null marks the end
    if (s.tooLong || s.partial.length > 0) s.lines.push(s.tooLong ? TOO_LONG : s.partial);
    s.lines.push(null);
    s.wake?.();
  });
  child.stderr.on("data", (chunk: Buffer) => { s.stderr = Buffer.concat([s.stderr, chunk]).subarray(-STDERR_BYTES); });
  try {
    if (await handshake(s)) await listTools(s);
  } catch (e) {
    await mcpClose(s);
    throw e;
  }
  return s;
}

async function handshake(s: McpSession): Promise<boolean> {
  // 3. Ask server/discover first. A current server answers it; an older one refuses it or stays silent.
  const reply = (await request(s, "server/discover", {}, Math.min(s.timeout, PROBE_SECONDS))) ?? {};
  const error = isObject(reply.error) ? reply.error : {};
  let result = isObject(reply.result) ? reply.result : {};
  if ("result" in reply || error.code === -32022) { // -32022: a current server that wants another version
    s.version = Array.isArray(result.supportedVersions) && result.supportedVersions.includes(PROTOCOL) ? PROTOCOL : "";
  } else {
    // 4. An older server: the initialize handshake, then the initialized notification.
    s.modern = false;
    result = await call(s, "initialize", { protocolVersion: LEGACY, capabilities: {},
      clientInfo: { name: CLIENT, version: "1.0.0" } });
    const version = result.protocolVersion;
    s.version = LEGACY_OK.find((v) => v === version) ?? ""; // only a version this client knows
  }
  if (!s.version) throw new Error("mcp: server " + s.name + " speaks none of the protocol versions this client knows.");
  if (!s.modern) send(s, { jsonrpc: "2.0", method: "notifications/initialized" });
  return isObject(result.capabilities) && "tools" in result.capabilities;
}

async function listTools(s: McpSession): Promise<void> {
  // 5. List the tools page by page, and turn each into an OpenAI tool with a prefixed, cleaned name.
  const prefix = "mcp__" + clean(s.name) + "__";
  let cursor: unknown = null;
  for (let page = 0; page < MAX_PAGES; page++) {
    const result = await call(s, "tools/list", typeof cursor === "string" ? { cursor } : {});
    for (const tool of Array.isArray(result.tools) ? result.tools : []) {
      if (!isObject(tool) || typeof tool.name !== "string" || tool.name === "") {
        s.skipped.push("a tool without a name");
        continue;
      }
      const name = Array.from(prefix + clean(tool.name)).slice(0, MAX_NAME).join("");
      if (s.names.has(name)) {
        s.skipped.push(tool.name + ": its name is the same as another tool's once cleaned");
        continue;
      }
      const schema = tool.inputSchema;
      const usable = isObject(schema) && (!("type" in schema) || schema.type === "object");
      const params: Json = usable ? { ...schema, type: "object" } : { type: "object" };
      if (!isObject(params.properties)) params.properties = {}; // a template or grammar may expect an object schema
      const text = tool.description;
      const description = typeof text === "string" ? Array.from(text).slice(0, MAX_DESCRIPTION).join("") : "";
      s.names.set(name, tool.name);
      s.tools.push({ type: "function", function: { name, description, parameters: params } });
    }
    cursor = result.nextCursor;
    if (typeof cursor !== "string" || cursor === "") return;
  }
}

export async function mcpCall(session: McpSession, name: string, args: string, maxChars = 10000): Promise<string> {
  // 1. Map the model's tool name back to the server's, and parse the arguments.
  const tool = session.names.get(name);
  if (tool === undefined) throw new Error("mcp: server " + session.name + " has no tool called " + name + ".");
  if (!Number.isInteger(maxChars) || maxChars < 1) throw new Error("mcp: max_chars must be at least 1.");
  let parsed: unknown = null;
  try {
    parsed = args.trim() === "" ? {} : JSON.parse(args); // small models send "" for no arguments
  } catch {
    parsed = null;
  }
  if (!isObject(parsed)) throw new Error("mcp: the arguments for " + name + " must be a JSON object.");

  // 2. Call the tool, then turn each content item into text.
  const result = await call(session, "tools/call", { name: tool, arguments: parsed });
  let parts = (Array.isArray(result.content) ? result.content : []).map(contentText);
  if (parts.length === 0 && "structuredContent" in result) parts = [JSON.stringify(result.structuredContent)];
  let text = parts.length > 0 ? parts.join("\n") : "(the tool returned no content)";

  // 3. Cap the text, and mark a tool error so the model can read it and try again.
  const chars = Array.from(text);
  if (chars.length > maxChars) {
    const more = chars.length - maxChars;
    text = chars.slice(0, maxChars).join("") + "\n[... " + more + " more characters not shown ...]";
  }
  return result.isError === true ? "The tool reported an error:\n" + text : text;
}

function contentText(value: unknown): string {
  // One content item as text. Only text reaches the model; other kinds are named, so it knows they exist.
  const item = isObject(value) ? value : {};
  const kind = string(item.type);
  const resource = isObject(item.resource) ? item.resource : {};
  if (kind === "text" && typeof item.text === "string") return item.text;
  if (kind === "resource" && typeof resource.text === "string") return resource.text;
  if (kind === "image" || kind === "audio") return "[" + kind + " " + string(item.mimeType) + " not shown]";
  if (kind === "resource_link") return "[link to resource " + string(item.uri) + "]";
  if (kind === "resource") return "[binary resource " + string(resource.uri) + " not shown]";
  return "[content of type " + (kind || "unknown") + " not shown]";
}

export async function mcpClose(session: McpSession): Promise<string> {
  // 1. Close the server's input, then wait; then SIGTERM to the group, then SIGKILL, each with a grace period.
  session.child.stdin.end();
  let ended = "killed";
  for (const [how, sig] of STEPS) {
    if (sig !== null) signalGroup(session.pid, sig); // the group, so whatever the server started stops too
    if ((await within(session.exited, GRACE_MS)) === null) continue;
    ended = how;
    break;
  }
  await session.exited; // at once, unless SIGKILL is still taking effect
  session.child.stdout.destroy(); // so Node can exit even if something the server started holds a pipe
  session.child.stderr.destroy();
  return ended;
}

async function call(s: McpSession, method: string, params: Json): Promise<Json> {
  // A request that must succeed: no answer in time and a JSON-RPC error are both errors.
  const reply = await request(s, method, params, s.timeout);
  if (reply === null) throw new Error("mcp: server " + s.name + " did not answer " + method + " within " +
    s.timeout + " second" + (s.timeout === 1 ? "" : "s") + ".");
  const message = isObject(reply.error) ? reply.error.message : null;
  if (reply.error !== undefined && reply.error !== null) throw new Error("mcp: server " + s.name + " refused " +
    method + ": " + (typeof message === "string" ? message : "no reason given"));
  return isObject(reply.result) ? reply.result : {};
}

async function request(s: McpSession, method: string, params: Json, seconds: number): Promise<Json | null> {
  // Send one request and read lines until its answer comes. Resolves to the reply, or null after seconds.
  if (s.stopped) throw new Error(STOPPED.replace("{}", s.name));
  const id = ++s.nextId;
  const meta = { "io.modelcontextprotocol/protocolVersion": PROTOCOL, "io.modelcontextprotocol/clientCapabilities": {},
    "io.modelcontextprotocol/clientInfo": { name: CLIENT, version: "1.0.0" } };
  send(s, { jsonrpc: "2.0", id, method, params: s.modern ? { ...params, _meta: meta } : params });
  const deadline = performance.now() + seconds * 1000;
  while (performance.now() < deadline) {
    const line = await nextLine(s, deadline);
    if (line === undefined) continue;
    if (line === null) {
      s.stopped = true;
      await within(s.stderrClosed, GRACE_MS); // so the error shows the last thing it wrote
      const tail = new TextDecoder().decode(s.stderr).replace(/[\r\n]+$/, "");
      throw new Error("mcp: server " + s.name + " stopped before it answered " + method + "." +
        (tail ? "\nThe end of its stderr:\n" + tail : ""));
    }
    if (line === TOO_LONG) throw new Error("mcp: server " + s.name + " sent a message too long to read while " +
      "answering " + method + ", so it was dropped.");
    let msg: unknown = null;
    try {
      msg = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(line));
    } catch {
      continue; // a line that is not JSON, such as a log line printed to stdout by mistake
    }
    if (!isObject(msg)) continue;
    if ("method" in msg && "id" in msg) { // a request from the server: answer ping, refuse the rest
      send(s, msg.method === "ping" ? { jsonrpc: "2.0", id: msg.id, result: {} }
        : { jsonrpc: "2.0", id: msg.id, error: { code: -32601, message: "Method not found" } });
    } else if (!("method" in msg) && msg.id === id) {
      return msg;
    }
  }
  send(s, { jsonrpc: "2.0", method: "notifications/cancelled", params: { requestId: id, reason: "timeout" } });
  return null;
}

function send(s: McpSession, message: Json): void {
  // A server that has gone is noticed by request, at the end of its output.
  if (!s.child.stdin.writableEnded) s.child.stdin.write(JSON.stringify(message) + "\n");
}

async function nextLine(s: McpSession, deadline: number): Promise<Line | undefined> {
  // The next line, or undefined at the deadline or when woken without a whole line.
  if (s.lines.length === 0) await within(new Promise<void>((done) => { s.wake = done; }), deadline - performance.now());
  s.wake = null;
  const line = s.lines.shift();
  if (s.lines.length < QUEUE_LINES) s.child.stdout.resume();
  return line;
}

function takeLines(s: McpSession, chunk: Buffer): void {
  // Split the output into lines; a line over maxLineBytes becomes TOO_LONG. Reading pauses while the queue is full.
  let start = 0;
  for (let i = 0; i < chunk.length; i++) {
    if (chunk[i] !== 10) continue;
    keepPart(s, chunk.subarray(start, i));
    s.lines.push(s.tooLong ? TOO_LONG : s.partial);
    s.partial = Buffer.alloc(0);
    s.tooLong = false;
    start = i + 1;
  }
  keepPart(s, chunk.subarray(start));
  if (s.lines.length >= QUEUE_LINES) s.child.stdout.pause();
  s.wake?.();
}

function keepPart(s: McpSession, part: Buffer): void {
  if (!s.tooLong) s.partial = Buffer.concat([s.partial, part]);
  s.tooLong = s.tooLong || s.partial.length > s.maxLineBytes;
  if (s.tooLong) s.partial = Buffer.alloc(0);
}

function signalGroup(pid: number, sig: NodeJS.Signals): void {
  try {
    process.kill(-pid, sig);
  } catch (e) {
    const code = (e as NodeJS.ErrnoException).code;
    if (code !== "ESRCH" && code !== "EPERM") throw e; // ESRCH: the group has gone already
  }
}

function within<T>(promise: Promise<T>, ms: number): Promise<T | null> {
  // The promise's value, or null after ms. The timer is cleared so it cannot keep Node running.
  let timer: NodeJS.Timeout | undefined;
  const late = new Promise<null>((done) => { timer = setTimeout(() => done(null), ms); });
  return Promise.race([promise, late]).finally(() => clearTimeout(timer));
}

function clean(text: string): string {
  // Tool names may hold only ASCII letters, digits, _ and -; anything else becomes _.
  return Array.from(text, (c) => (/^[A-Za-z0-9_-]$/.test(c) ? c : "_")).join("");
}

function isObject(value: unknown): value is Json {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function string(value: unknown): string {
  return typeof value === "string" ? value : "";
}
