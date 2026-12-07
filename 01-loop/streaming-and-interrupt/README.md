# streaming-and-interrupt

`streaming-and-interrupt` reads a model's streamed reply as it arrives, shows each piece live, and stops on request, keeping the text received so far.

Known as: streaming, server-sent events (SSE), `stream: true` (OpenAI-compatible servers), Esc to interrupt (Claude Code, opencode, pi), Control-C to interrupt (Aider).

## What it does

With `"stream": true` in the request, a model server sends each piece of the reply as soon as it is written, instead of the whole reply at the end. `read_stream` reads that stream and does three jobs at once:

- It passes every piece of text to your `on_text` callback, so a terminal or chat window can show the answer as it is written.
- It joins the pieces into ==the same reply shape the non-streamed client returns==, so the rest of the agent does not need to know the reply was streamed.
- It asks your `should_stop` function after every chunk. When that says yes, it closes the stream and returns what had arrived, with `finish_reason` set to `"interrupted"`.

An OpenAI-compatible stream is one event per `data:` line:

```
data: {"choices":[{"delta":{"content":"Hel"},"finish_reason":null}]}
data: {"choices":[{"delta":{"content":"lo"},"finish_reason":"stop"}]}
data: [DONE]
```

## The problem

Streaming looks like a display feature, but it changes how the reply must be read, and a careless reader breaks the agent quietly.

- **Tool calls arrive in pieces:** The id and name come once, then the arguments arrive a few characters at a time, such as `{"pa` and then `th":"a.txt"}`. A reader that acts on each chunk runs tools with broken arguments.
- **The user wants to stop:** A model heading the wrong way can write for minutes. Killing the program loses the text already shown.
- **Local servers send more than events:** Keep-alive comments, Windows line endings, errors mid-stream and streams that end without `[DONE]` each crash a naive reader or lose text.

## Flowchart

The whole function at a glance. It is one loop over chunks, and every way out closes the stream first.

```flowchart
start: READ-STREAM(read, close, on_text, should_stop)
loop:
if: Read limit reached? | yes: end: Close, error
step: Read the next chunk
if: Stop requested? | yes: end: Close, return the text so far, no calls
if: Past max_bytes? | yes: end: Close, error
step: Cut out complete lines, skip pings and comments
if: A data: [DONE] line? | yes: end: Close, return the reply
if: An error object? | yes: end: Close, error with the server's message
step: Merge the pieces and show new text live
if: Stream ended? | yes: end: Close, return the reply or an error
again:
```

## Algorithm

The same path in words. Steps 1 to 3 read the stream, step 4 builds the reply, and steps 5 to 7 end the read.

1. **Read and check:** Read one chunk, then ask `should_stop`. If it says yes, stop and keep what arrived before this chunk. Count the bytes, so a broken server cannot fill memory. {lines 3-7}
2. **Cut lines:** A chunk can end mid-line or even mid-character, so the unfinished end waits for the next chunk. {line 8}
3. **Keep data lines:** Only `data:` lines carry the reply. Comments such as `: ping`, blank lines and data that is not JSON are skipped. `[DONE]` ends the reply, and an error object ends the read with the server's message. {lines 9-13}
4. **Merge:** Add each text piece to the content or the reasoning and pass it to `on_text`. Join tool-call pieces by `index`, keeping the first id and name and adding every piece of the arguments. {lines 14, 19-26}
5. **End of stream:** A stream that stops without `[DONE]` is complete if a finish reason arrived, and cut off if not. {lines 15-17}
6. **Close:** Every way out closes the stream, which tells the server to stop generating for a reader who has left. {lines 5, 7, 11, 13, 16, 18}
7. **Build the reply:** Give it the client's shape. A stopped reply keeps its text but ==drops every tool call==. {lines 5, 27-29}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
READ-STREAM(read, close, on_text, should_stop, max_bytes, max_chunks)
 1  r ← empty reply; pending ← ""; total ← 0
 2  for n ← 1 to max_chunks do
 3      chunk ← read()                              ▷ empty at the end of the stream
 4      if should_stop() then
 5          close(); return r without tool calls, finish_reason "interrupted"
 6      total ← total + bytes(chunk)
 7      if total > max_bytes then close(); error "passed the limit"
 8      lines, pending ← SPLIT-LINES(pending + chunk)  ▷ the end also ends a line
 9      for each line in lines do
10          if line does not start with "data:" then skip it   ▷ ": ping", blank
11          if its data is [DONE] then close(); return REPLY(r)
12          event ← its data parsed as JSON; skip the line if that fails
13          if event has an error then close(); error with its message
14          MERGE(r, event, on_text)
15      if chunk is empty then                      ▷ ended without [DONE]
16          close(); if r has no finish_reason then error "ended before"
17          return REPLY(r)
18  close(); error "passed the limit of max_chunks chunks"

MERGE(r, event, on_text)
19  if event.usage.prompt_tokens is a whole number then r.usage ← event.usage
20  c ← event.choices[0]; if there is none then return   ▷ a usage-only chunk
21  if c.finish_reason is set then r.finish_reason ← c.finish_reason
22  for each kind, text in reasoning, content of c.delta do
23      if text ≠ "" then append text to r[kind]; on_text(kind, text)
24  for each piece in c.delta.tool_calls do
25      call ← r.calls[piece.index], a new call if the index is new
26      keep call's first id and name; append piece's arguments to call's

REPLY(r)
27  give each call without an id the id "call_" + its position from 1
28  if r has calls and r.finish_reason ≠ "length" then set it to "tool_calls"
29  return r in the client's shape, finish_reason "stop" if none arrived
```

When a server leaves out `index`, line 25 uses a simpler rule, so a piece with an id starts a new call and a piece without one continues the last.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Drop only the unfinished tool call, or all of them?** All of them. The last call may be cut off mid-arguments, and running an edit with half its arguments is unsafe. The earlier calls are complete, but the user pressed stop, and a call kept without a result would break the next request. With no calls, a stopped reply can always join the conversation.
- **Check for a stop before or after each read?** After. A read waits for the server, so checking once it returns means nothing new is shown after the user asked to stop. The cost is that a stop waits for the next chunk.
- **Follow the full server-sent events format?** Only the part chat servers use. Each `data:` line is one event. The format allows one event over several lines, but chat servers do not send that, and reading by line also survives a server that leaves out the blank line between events.
- **Skip a line that is not JSON, or fail?** Skip it, so a stray keep-alive word cannot end a long reply. Real errors arrive as JSON with an `error` field, and those do end the read.
- **Fail when the stream is cut off?** Yes, unless a finish reason arrived, because a reply cut mid-sentence may also be cut mid-tool-call. The shown text is not lost, since the caller saw it through `on_text`.

## Use it

Send the request with `"stream": true` and hand `read_stream` the response's read and close functions. Set the stop flag from your Esc or Control-C handler.

```python
import json, threading, urllib.request
from streaming_and_interrupt import read_stream

stop = threading.Event()             # stop.set() from your Esc or Control-C handler
body = {"model": "my-model", "messages": messages, "stream": True}
request = urllib.request.Request("http://localhost:8080/v1/chat/completions",
                                 json.dumps(body).encode(), {"Content-Type": "application/json"})
with urllib.request.urlopen(request) as response:
    reply = read_stream(response.read1, response.close, should_stop=stop.is_set,
                        on_text=lambda kind, text: kind == "content" and print(text, end="", flush=True))
messages.append(reply["message"])    # safe even when interrupted: it has no tool calls
```

## Code

The same function in three languages. Each file is complete on its own, so copy one, pass in your stream, and call it.

{{code}}

## On local models

Servers on your own machine stream in ways hosted APIs rarely do.

- **Silence before the first token:** During a long prompt, llama.cpp sends `: ping` comments to keep the connection open, and they are skipped. A stop waits for the next chunk or ping, so to stop sooner, also cancel the request, for example with an `AbortController` in TypeScript.
- **Thinking in its own field:** llama.cpp uses `reasoning_content` and newer vLLM `reasoning`. Both reach `on_text` as `"reasoning"` and stay out of the answer. `<think>` tags inside the answer are not separated here, so apply the client's `strip_think` to the finished content.
- **A server that ignores streaming:** It sends one plain JSON body. The error says no events arrived, so use the ordinary client.
- **Tool calls without `index`, or with the name repeated:** Both are merged correctly (pseudocode lines 25 and 26).

## How it was tested

{{verified}}

## In real tools

How other tools document streaming and stopping. Nothing here is copied from them.

- **Claude Code:** Esc is documented as stopping "the current response or tool call mid-turn" while keeping the work done so far. [Interactive mode](https://code.claude.com/docs/en/interactive-mode)
- **Aider:** Control-C is documented as always safe, and the partial response stays in the conversation, as a stopped reply can here. [In-chat commands](https://aider.chat/docs/usage/commands.html)
- **opencode and pi:** Escape is documented as interrupting the session or stopping the current task. [opencode keybinds](https://opencode.ai/docs/keybinds), [pi usage.md](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/usage.md)
- **Codex CLI:** Its app server documents `turn/interrupt`, which ends a turn with the status `interrupted`, and its configuration an idle timeout for SSE streams. [App server](https://learn.chatgpt.com/docs/app-server), [config reference](https://learn.chatgpt.com/docs/config-file/config-reference)
- **OpenAI API and llama.cpp:** OpenAI documents the chunk format and a final usage chunk with empty `choices`, which an interrupted stream may never send. llama.cpp documents comment pings during silence, every 30 seconds by default. [Chat API reference](https://developers.openai.com/api/reference/resources/chat), [llama.cpp server](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md)
