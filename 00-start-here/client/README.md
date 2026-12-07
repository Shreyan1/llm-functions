# client

`client` calls any OpenAI-compatible chat endpoint and normalises each reply into one fixed shape, so agent code works the same on any server.

Known as: LLM API client, response normalisation.

## What it does

Every function in this project takes one argument, `llm(messages, tools)`, and never talks to the network itself. This page is where `llm` comes from. `make_llm(base_url, model)` builds it, and it is ==the only network code in the project==.

Each call to `llm` makes one `POST {base_url}/chat/completions` request, with no streaming and temperature 0 by default. Python and TypeScript also take a temperature and a timeout; Rust's `make_llm(base_url, model, api_key, max_tokens)` fixes temperature 0 and a timeout of 600 s. The reply then goes through `normalise`, which turns whatever the server sent into ==one fixed reply shape==:

```
server   content "<think>2+2</think>The answer is 4.", finish_reason "stop"
reply    content "The answer is 4.", reasoning "2+2", finish_reason "stop", usage null
```

The reply always has the same four fields, namely `message` (role, content and, when there are any, tool calls), `usage` (token counts, or null), `finish_reason` and `reasoning`. When the request itself fails (an HTTP error status, no connection, or a body that is not JSON or is over 10 MB), `llm` raises an error instead.

## The problem

Local servers all speak the OpenAI chat format, but each with its own accent. The same model gives differently shaped replies depending on the server and its settings, so code that reads the raw response works on one model and breaks on the next.

These are the differences that come up most:

- **Thinking in the answer:** A reasoning model's thoughts arrive inside the content, wrapped in `<think>` tags, or with only the closing tag.
- **Tool calls left as text:** The server could not parse the model's tool call, so it returns it as plain text instead of in `tool_calls`.
- **Arguments as an object:** The format says arguments are a JSON string, but some servers send an object.
- **Calls with no id:** Without an id, the tool result has nothing to point back to.

The client repairs all of these once, so the rest of the code can assume a clean reply.

## Flowchart

The whole of `normalise` at a glance. It fails only when the server sent no choices; everything else is repaired.

```flowchart
start: NORMALISE(server reply)
if: No choices? | yes: end: Error
step: Take content and reasoning from the first choice
step: Move think-tag text out of the content into reasoning
if: No tool calls from the server? | yes: step: Recover tool-call blocks left in the text
step: Repair each call: arguments as JSON text, an id for every call
if: Tool calls, and not cut off? | yes: step: Finish reason becomes tool_calls
step: Keep usage only if prompt tokens is a whole number
end: Return message, usage, finish reason, reasoning
```

## Algorithm

The same path in words. Steps 1 and 2 clean up the text, steps 3 and 4 make the tool calls usable, and steps 5 and 6 settle the two remaining fields.

1. **Read:** Take the first choice. Content or reasoning that is not text becomes empty, because every later step expects a string. {lines 1-4}
2. **Strip thinking:** Move any `<think>` text out of the content into `reasoning`, unless the server already sent a reasoning field, which wins. {lines 5-7}
3. **Recover calls:** If the server sent no tool calls, look for `<tool_call>` blocks in the text and parse each one. Stop at the first block that does not parse and leave it, and everything after it, as text. {lines 8-13}
4. **Repair calls:** Arguments become a JSON string, and missing arguments become `"{}"`. A missing id becomes `call_<n>`, so the tool result can point at it. {lines 14-18}
5. **Finish reason:** Becomes `tool_calls` when there are calls, because some servers say `stop` after one. The exception is `length`, which is kept. {lines 19-20}
6. **Usage:** Kept only when the prompt token count is a whole number; otherwise it is null, so callers know to estimate. {lines 21-23}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
NORMALISE(data, counter)
 1  if data.choices is empty then error "response has no choices"
 2  choice ← data.choices[0];  m ← choice.message
 3  content ← m.content if it is text else ""
 4  reasoning ← m.reasoning_content or m.reasoning or ""     ▷ "" if not text
 5  for each <think>…</think> in content do          ▷ lone </think>: all before it
 6      move its text out of content into thought
 7  if reasoning = "" then reasoning ← thought
 8  calls ← m.tool_calls
 9  if calls is empty then
10      for each <tool_call>…</tool_call> in content do  ▷ unclosed last: to the end
11          call ← PARSE_TOOL_CALL(text between the tags)
12          if call = none then stop                    ▷ the rest stays as text
13          move the block out of content;  append call to calls
14  for each call in calls do
15      if call.arguments is missing then call.arguments ← "{}"
16      else if it is not text then call.arguments ← JSON(call.arguments)
17      if call.id is missing then
18          counter ← counter + 1;  call.id ← "call_" + counter
19  finish ← choice.finish_reason or "stop"
20  if calls is not empty and finish ≠ "length" then finish ← "tool_calls"
21  usage ← null
22  if data.usage.prompt_tokens is an integer then
23      usage ← {prompt_tokens, completion_tokens or 0}
24  return {message: (assistant, content, calls), usage, finish, reasoning}
```

One block of text inside `<tool_call>` is read by a helper. It accepts the two forms small models actually write:

```pseudocode
PARSE_TOOL_CALL(text)
 1  text ← trim(text)
 2  if text = "<function=" name ">" body "</function>" then     ▷ Qwen3 XML form
 3      args ← empty map                                    ▷ keys in order seen
 4      for each <parameter=key>value</parameter> in body do
 5          if the closing tag is missing then return none
 6          args[key] ← value less one leading and one trailing newline
 7      if name = "" then return none
 8      return {name, arguments: args}                     ▷ values stay strings
 9  j ← PARSE_JSON(text);  if that fails then return none
10  if j is not an object or j.name is not text then return none
11  return {name: j.name, arguments: j.arguments if present else j.parameters}
```

- `counter` belongs to one client, so invented ids keep counting across calls and stay unique within a conversation.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Repair in the client or in each function?** In the client. Every function then sees one clean reply, and a new server quirk is fixed in one place instead of in every function.
- **Which text tool-call forms?** JSON and Qwen3's XML inside `<tool_call>`. The XML form is what Qwen3.5's own chat template asks for. Other formats need their own parser.
- **What about a bad block?** Recovery stops there, and the rest stays text. It keeps the calls before the bad block rather than guessing at it. vLLM's Hermes parser drops every call instead.
- **Why keep `"length"` with tool calls?** ==The last tool call may be incomplete==, and the caller must see that before running it.
- **Why keep the thinking text?** It goes to `reasoning` rather than being thrown away, so callers can log or show it. It never stays in `content`, where it would be sent back to the model and read as the answer.

## Use it

Build one client and pass it to every function. `from_env()` reads the same settings from environment variables.

```python
from llm import make_llm, from_env

llm = make_llm("http://localhost:8080/v1", "my-model", max_tokens=2048)
# or: llm = from_env()   reads LLM_BASE_URL, LLM_MODEL, LLM_API_KEY, LLM_MAX_TOKENS

reply = llm([{"role": "user", "content": "What is 2+2?"}])
print(reply["message"]["content"], reply["finish_reason"], reply["usage"])

tools = [{"type": "function", "function": {"name": "read_file", "parameters": {"type": "object"}}}]
reply = llm([{"role": "user", "content": "Read notes.txt"}], tools)
for call in reply["message"].get("tool_calls", []):
    print(call["id"], call["function"]["name"], call["function"]["arguments"])
```

There are no retries and no streaming. If you need them, add them in your own wrapper around `llm`.

## Code

The same client in three languages. Python and TypeScript use only the standard library; Rust uses `serde_json` and `ureq` 2.

{{code}}

## On local models

Each repair in `normalise` exists because a real server or model needed it. These are the cases it handles.

- **Thinking leaks into the answer:** Sometimes only the closing tag appears, because the chat template already wrote the opening tag into the prompt. The client moves that text to `reasoning` (pseudocode lines 5 to 7).
- **Tool call left as text:** The client recovers calls the server could not parse (pseudocode lines 9 to 13), even when the closing tag is missing.
- **Qwen3 writes XML:** Values come back as strings, because the client has no schema to convert them with. `tool-calling` turns `"5"` into 5 where the schema says integer.
- **Llama writes `parameters`:** Accepted in place of `arguments`.
- **Arguments as an object, or no id:** Both repaired (pseudocode lines 15 to 18).
- **"stop" after a tool call:** The finish reason becomes `tool_calls` (pseudocode line 20).

## How it was tested

{{verified}}

## In real tools

Other tools and models that meet the same quirks, and what each does. Nothing here is copied from them.

- **llama.cpp server:** The `--reasoning-format` flag leaves thoughts in the content, moves them to `reasoning_content`, or both. [Server README](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md)
- **aider:** Removes reasoning tag pairs, and everything before a lone closing tag. [reasoning_tags.py](https://github.com/Aider-AI/aider/blob/main/aider/reasoning_tags.py)
- **vLLM:** The Hermes parser accepts an unclosed last `<tool_call>` and returns all text if any block fails. [hermes_tool_parser.py](https://github.com/vllm-project/vllm/blob/main/vllm/tool_parsers/hermes_tool_parser.py)
- **Qwen3.5-2B:** The chat template asks for `<function=...>` and `<parameter=...>` blocks inside `<tool_call>`. [chat_template.jinja](https://huggingface.co/Qwen/Qwen3.5-2B/blob/main/chat_template.jinja)
- **Llama 3.2:** The documented JSON call form uses `parameters`. [Prompt format](https://github.com/meta-llama/llama-models/blob/main/models/llama3_2/text_prompt_format.md)
