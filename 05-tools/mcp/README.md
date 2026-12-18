# mcp

`mcp` starts a Model Context Protocol server as a subprocess and turns its tools into OpenAI-style tools, so an agent can call them.

Known as: MCP client, MCP servers (Claude Code, Codex CLI, Gemini CLI, opencode), extensions (Goose), Model Context Protocol.

## What it does

The Model Context Protocol (MCP) is a shared way to offer tools to any agent. A server for files, a database or an issue tracker is written once, and every agent that speaks MCP can use it. `mcp` is the agent's side, over stdio, where the server is a child process that reads JSON lines on its input and writes them on its output.

It has three parts. `mcp_connect` starts the server, agrees on a protocol version and lists the tools. `mcp_call` runs one tool call from the model and returns text. `mcp_close` stops the server. No model calls. For example (the tool name is an example):

```python
session = mcp_connect("files", ["npx", "-y", "@modelcontextprotocol/server-filesystem", "/my/project"])
session["tools"]   ->  [{"type": "function", "function": {"name": "mcp__files__read_text_file", ...}}, ...]
mcp_call(session, "mcp__files__read_text_file", '{"path": "/my/project/README.md"}')
                   ->  "# My project\n..."
```

The definitions go into your request next to your own tools, so the model sees ==one list of tools==.

## The problem

One JSON object per line in each direction looks simple. Most of the work is in what goes wrong:

- **The server misbehaves:** It prints logs to stdout, sends notifications or requests of its own between replies, crashes, or never answers.
- **The pipes block:** A server whose stderr nobody reads stops when the pipe fills, and one huge reply can fill memory.
- **Its tools do not fit:** MCP names may contain dots and clash across servers, schemas may be missing, and results are lists of text, images and links.
- **The protocol has two eras:** The current version, 2026-07-28, has no handshake, but servers written for earlier versions expect one.

## Flowchart

The whole of `mcp_connect` at a glance. A second chart shows `request`, the loop that every call goes through.

```flowchart
start: MCP_CONNECT(name, command, env)
if: Bad argument, or cannot start? | yes: end: Error
step: Start the server in its own process group, no shell
step: Ask server/discover, waiting at most 5 seconds
if: Answered by a current server? | no: step: Older server: initialize, then initialized
if: No protocol version in common? | yes: end: Stop the server, error
if: Server offers no tools? | yes: end: Return the session with no tools
loop:
step: Ask tools/list for the next page
step: Name each tool mcp__server__tool, skip clashes
if: Another page, fewer than 20 so far? | no: exit
again:
end: Return the session and its tools
```

```flowchart
start: REQUEST(session, method, params, seconds)
step: Send the request with the next id
loop:
if: Time left? | no: exit
if: Output ended? | yes: end: Error with the end of stderr
if: Line too long? | yes: end: Error
if: Not a JSON object? | yes: step: Skip it, such as a log line | again
if: A request from the server? | yes: step: Answer ping, refuse the rest | again
if: The reply with our id? | yes: end: Return it
again:
step: Send notifications/cancelled
end: Return none, so the caller reports a timeout
```

## Algorithm

The same path through `mcp_connect` in words. Step 1 starts the server, steps 2 to 4 agree on a version, and step 5 collects the tools.

1. **Start:** Check the arguments, then run the command as a list, never through a shell, in a new process group. Background readers split stdout into lines and keep the end of stderr, so neither pipe blocks the server. {lines 1-4}
2. **Probe:** Send `server/discover` with the version in `_meta`. A current server answers it, or answers -32022 if it wants another version. {lines 5-8}
3. **Fall back:** Any other error, or no answer within 5 seconds, means an older server, which gets `initialize` with version 2025-11-25. {lines 9-13}
4. **Agree:** With no version in common, stop the server and fail. An older server then gets `notifications/initialized`, and a server without tools is done. {lines 14-16}
5. **List:** Ask `tools/list` for at most 20 pages, following `nextCursor`. Each tool gets a prefixed, cleaned name, a repaired schema and a capped description. {lines 17-28}

## Pseudocode

The exact version. Line numbers on this page refer to `MCP_CONNECT` unless another function is named.

```pseudocode
MCP_CONNECT(name, command, env, timeout, max_line_bytes)
 1  if name is blank, command is empty, timeout < 1 or max_line_bytes < 1 then error
 2  p ← START(command, env)                ▷ a list, no shell, own process group
 3  in the background do READ_LINES(stdout of p) and KEEP_TAIL(stderr of p)
 4  s ← new session for p with modern ← true
 5  reply ← REQUEST(s, "server/discover", {}, min(timeout, 5))
 6  if reply has a result or reply.error.code = −32022 then
 7      s.version ← PROTOCOL if PROTOCOL is in reply.result.supportedVersions
 8      caps ← reply.result.capabilities
 9  else                                        ▷ an older server, or no answer
10      s.modern ← false
11      r ← CALL(s, "initialize", {LEGACY, no capabilities, client name})
12      s.version ← r.protocolVersion if it is in LEGACY_OK
13      caps ← r.capabilities
14  if s.version is unset then CLOSE(s); error NO_VERSION
15  if not s.modern then SEND(s, "notifications/initialized")
16  if caps has no "tools" then return s
17  cursor ← none
18  for page ← 1 to 20 do
19      result ← CALL(s, "tools/list", {cursor} if cursor else {})
20      for each t in result.tools do
21          n ← first 64 characters of "mcp__" + CLEAN(name) + "__" + CLEAN(t.name)
22          if t has no name or n is in s.names then add t to s.skipped; continue
23          schema ← t.inputSchema if it is an object schema, else {}
24          schema.type ← "object"; add empty properties if missing
25          s.names[n] ← t.name
26          append {n, first 2,000 characters of t.description, schema} to s.tools
27      cursor ← result.nextCursor
28      if cursor is not a non-empty string then return s
```

```pseudocode
REQUEST(s, method, params, seconds)
 1  if s.stopped then error STOPPED
 2  s.next_id ← s.next_id + 1;  id ← s.next_id
 3  if s.modern then params._meta ← {PROTOCOL, no capabilities, client name}
 4  SEND(s, {jsonrpc: "2.0", id, method, params})
 5  while seconds have not passed do
 6      line ← next line from the queue, waiting until the deadline at most
 7      if the output has ended then
 8          s.stopped ← true; wait up to 2 seconds for stderr to close
 9          error "stopped before it answered" + the end of stderr
10      if line was too long then error TOO_LONG
11      msg ← PARSE_JSON(line), skipping the line if it is not an object
12      if msg has a method and an id then                ▷ the server asks us
13          SEND(s, an empty result if msg.method = "ping", else error −32601)
14      else if msg has no method and msg.id = id then return msg
15  SEND(s, notifications/cancelled for id)
16  return none
```

```pseudocode
MCP_CALL(s, name, arguments, max_chars)
 1  tool ← s.names[name];  if there is none then error NO_TOOL
 2  args ← {} if arguments is blank, else PARSE_JSON(arguments)
 3  if args is not an object then error BAD_ARGUMENTS
 4  r ← CALL(s, "tools/call", {name: tool, arguments: args})
 5  parts ← CONTENT_TEXT(c) for each c in r.content
 6  if parts is empty and r has structuredContent then parts ← [JSON(it)]
 7  text ← parts joined by newlines, or NO_CONTENT if there are none
 8  if length(text) > max_chars then text ← its first max_chars characters + CUT
 9  if r.isError = true then text ← "The tool reported an error:\n" + text
10  return text
```

```pseudocode
MCP_CLOSE(s)
1  close the server's stdin
2  for each (how, signal) in (exited, none), (terminated, TERM), (killed, KILL) do
3      if signal ≠ none then send signal to the process group
4      if the server exits within 2 seconds then return how
5  wait for the server to exit
6  return "killed"
```

Behind these lines:

- `CALL` is `REQUEST` with the session's timeout, raising an error for no answer and for a JSON-RPC error.
- `CONTENT_TEXT` returns text, and names anything else, such as `[image image/png not shown]`.
- Any error after line 4 of `MCP_CONNECT` stops the server first, so no process is left behind.
- `READ_LINES` drops a line over `max_line_bytes` and reads ahead at most 16 lines, so a flood of output makes the server wait instead of filling memory.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Which protocol version?** ==Both eras==, by the probe and fallback that the [stdio transport page](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/stdio) recommends. An older server that ignores the probe costs up to 5 seconds at start.
- **How are tools named?** `mcp__<server>__<tool>`, with anything but ASCII letters, digits, `_` and `-` turned into `_`, cut to the 64 characters OpenAI's API allows. A name that clashes after cleaning is skipped and listed in `skipped`, never renamed.
- **What does a failed tool look like?** A result marked `isError` comes back as text that says so, because the model can read it and try again. A timeout, crash or refused call raises an error whose text is also written for the model.
- **What about requests from the server?** `ping` gets an empty reply and anything else "method not found", because the client offers no capabilities.
- **How does it stop a server?** It closes its input, then sends SIGTERM, then SIGKILL, two seconds apart, as the specification describes. Signals go to the process group, so children started through `npx` stop too.
- **What is left out?** Resources, prompts, sampling, elicitation, roots, progress, change notifications, the HTTP transport, OAuth, Windows and restarts. A crashed server stays stopped, and `mcp_call` says so.

## Use it

Connect once, add the session's tools to your own, and send each call that names one of them to `mcp_call`.

```python
from mcp import McpError, mcp_call, mcp_close, mcp_connect
session = mcp_connect("files", ["npx", "-y", "@modelcontextprotocol/server-filesystem", "/my/project"])
reply = llm(messages, my_tools + session["tools"])
messages.append(reply["message"])
for call in reply["message"].get("tool_calls", []):
    name, args = call["function"]["name"], call["function"]["arguments"]
    try:
        result = mcp_call(session, name, args) if name in session["names"] else run_my_tool(name, args)
    except McpError as e:
        result = str(e)   # the error text is written for the model
    messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})
mcp_close(session)
```

## Code

The same client in three languages. Each file is complete on its own and runs on Linux and macOS; Python needs 3.11 or newer.

{{code}}

## On local models

Server tools are usually written with large hosted models in mind. These are the problems small ones have, and what the code does.

- **Too many tools:** One server can bring dozens, and a small model chooses worse as the list grows. Pass only those you need, or load them on demand with `deferred-tools`.
- **Empty arguments:** Small models often send `""` for a tool without parameters. It is read as `{}` (pseudocode line 2 of `MCP_CALL`).
- **Bad arguments or a wrong name:** Malformed JSON, a list instead of an object, or a name without its prefix gives an error naming the tool, so the model can correct itself.
- **Odd schemas:** A missing schema, or one without `type` or `properties`, becomes an object schema, so every tool reaches the chat template in the same shape.
- **Huge results:** Text is cut at 10,000 characters by default, with a note of how much is missing. Images are named, not sent.

## How it was tested

{{verified}}

## In real tools

Five agents that use MCP servers, and what each is documented as doing. Nothing here is copied from them.

- **Claude Code:** Documented as naming tools `mcp__<server>__<tool>`, leaving out names over 128 characters, and limiting output to 25,000 tokens by default. [MCP](https://code.claude.com/docs/en/mcp)
- **Codex CLI:** Documented with a 10-second start timeout, a 60-second tool timeout, and lists of tools to allow or deny. [MCP](https://learn.chatgpt.com/docs/extend/mcp?surface=cli)
- **Gemini CLI:** Documented as naming tools `mcp_{serverName}_{toolName}`, shortening names over 63 characters in the middle, and cleaning schemas for its API. [MCP servers](https://geminicli.com/docs/tools/mcp-server/)
- **opencode:** Documented as naming tools `<server>_<tool>` and warning that MCP tools use up the model's context. [MCP servers](https://opencode.ai/docs/mcp-servers/)
- **Goose:** Its source names each tool `<extension>__<tool>`, and recovers a name in which the model turned the `__` into a dot. [mcp/mod.rs](https://github.com/aaif-goose/goose/blob/a4a4edd92e170979f97617ec5fcad3357d74b2a4/crates/oi-kit-agent/src/mcp/mod.rs)
