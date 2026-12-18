# fake-server

`fake-server` is a scripted OpenAI-compatible model server for tests. It returns preset replies in order and records every request it receives.

Known as: mock LLM server, scripted model, test double.

## What it is

A test against a real model is slow and gives a slightly different answer each time, so it cannot check exact behaviour. The scripted tests on every page here run against this server instead. It looks like a model server from the outside, but it only says what the test told it to say.

- A small OpenAI-compatible HTTP server in one Python file, standard library only.
- Each request gets ==the next scripted reply==, in order. The test runner (`tools/run_tests.py`) starts it in-process and loads a new script for each test case.
- The server logs every request body, so a test can check ==exactly what the code sent== to the model.

## How it works

For one chat request, the server logs it, takes the next reply and turns that reply into a response.

### Flowchart

One `POST /v1/chat/completions` request at a glance. A reply with `raw_message` goes straight down the main line, because its message is used as written.

```flowchart
start: POST /v1/chat/completions
step: Log the request body
step: Take the next reply from the script
if: Script empty? | yes: end: HTTP 500 error
if: Reply has a status? | yes: end: That status and the error
if: No raw_message? | yes: step: Build the message from content and tool calls
step: Finish reason: as given, else tool_calls or stop
end: HTTP 200: a chat.completion body, with usage if given
```

### Algorithm

The same path in words. Steps 1 to 3 decide whether there is a reply to send, and steps 4 to 6 turn it into a response.

1. **Route:** Any POST path that does not end in `/chat/completions` gets HTTP 404, apart from `/__script`. {line 1}
2. **Log and take:** Record the request body and remove the next reply from the script, under a lock so parallel requests cannot take the same reply. The request is counted even when no reply is left, and that count numbers the response. {lines 2-6}
3. **Errors:** An empty script gives HTTP 500, so a test that makes one request too many fails loudly. A reply with `status` sends that status with its error message, to imitate a server failing. {lines 7-8}
4. **Build the message:** A `raw_message` is used exactly as written. Otherwise the message is built from `content` and `tool_calls`, each call getting an id and its arguments as compact JSON text. {lines 10-18}
5. **Finish reason:** The reply's own value if it gives one, otherwise `tool_calls` when the message has calls and `stop` when it does not. {line 19}
6. **Send:** Wrap the message in a `chat.completion` body, add `usage` only if the reply has it, and send it with HTTP 200. {lines 9, 20-22}

### Pseudocode

The exact version, as `fake_server.py` does it.

```pseudocode
CHAT(path, body)
 1  if path does not end in "/chat/completions" then send 404 {error: "not found"}
 2  request ← JSON(body)                                      ▷ empty body: {}
 3  with the lock held do
 4      append request to the log
 5      reply ← the first scripted reply, removed; none if there is none
 6      served ← served + 1;  index ← served
 7  if reply = none then send 500 {error: "fake server: the script has no more replies"}
 8  else if reply has status then send reply.status {error: reply.error or "scripted error"}
 9  else send 200 BUILD(reply, index)
BUILD(reply, index)
10  if reply has raw_message then
11      message ← reply.raw_message;  has_calls ← message.tool_calls is not empty
12  else
13      message ← {role: assistant, content: reply.content if given else ""}
14      for each call in reply.tool_calls, n counting from 0 do
15          arguments ← compact JSON(call.arguments if given else {})
16          add {id: call.id if given else "call_" + index + "_" + n, function: name, arguments}
17      if any calls were added then message.tool_calls ← them
18      has_calls ← any calls were added
19  finish ← reply.finish_reason if given else ("tool_calls" if has_calls else "stop")
20  response ← {id: "fake-" + index, object: "chat.completion", model: "fake",
                choices: [{index: 0, message, finish_reason: finish}]}
21  if reply has usage then response.usage ← reply.usage
22  return response
```

## Endpoints

The server has one endpoint for the code under test and two for the test itself, one to load a script and one to read back what happened.

- `POST /v1/chat/completions`: Returns the next reply as a `chat.completion` body. When no replies are left, it returns HTTP 500. Any POST path ending in `/chat/completions` is treated the same way.
- `POST /__script` with `{"replies": [...]}`: Loads a new script and clears the log. The request counter used in tool-call ids starts again too.
- `GET /__log`: `{"requests": [...], "remaining": n}`, where `n` is the number of replies not yet used.
- Any other path gets HTTP 404 with `{"error": "not found"}`.

## Reply forms

A script is a list of replies, one per request. Each reply is a small JSON object, and its keys choose what the server sends back:

```json
{"content": "Hello"}
{"tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}}]}
{"content": "...", "usage": {"prompt_tokens": 900, "completion_tokens": 40}}
{"status": 500, "error": "overloaded"}
{"raw_message": {...}}
```

- Tool calls get ids `call_<request>_<n>` unless the reply gives one; arguments are sent as a JSON string. `<request>` counts requests from 1 since the script was loaded, and `<n>` counts calls within the reply from 0.
- `finish_reason` is `tool_calls` when there are tool calls, else `stop`. A reply can set its own `finish_reason`, for example `length` to imitate a reply cut off at the output limit.
- `raw_message` is sent as the message exactly as written, to imitate a server quirk such as arguments sent as an object or a tool call with no id.
- `status` sends that HTTP status with `{"error": ...}` as the body. It is checked before anything else in the reply.
- `usage` is copied into the response only when the reply has it.

## Run it

Most of the time the test runner starts the server for you. Run it by hand when you want to try a function against fixed replies, or debug a test.

```sh
python3 00-start-here/fake-server/fake_server.py --port 8089 --script replies.json
```

- `--script` is a JSON file holding a list of replies; leave it out and load one later with `POST /__script`. `--port` defaults to 8089.
- The server listens on 127.0.0.1 and prints its base URL; point `LLM_BASE_URL` at it. Stop it with Ctrl-C.
- In Python, `server, state, base_url = start(replies=[...])` serves on a background thread; port 0 picks a free one.
