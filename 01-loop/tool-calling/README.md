# tool-calling

`tool-calling` runs the tool calls in a model's reply, checking and repairing arguments, and returns each result or error as a `tool` message.

Known as: tool calling, function calling, tool execution.

## What it does

When a model wants to use a tool, it does not run anything itself. Its reply holds one or more *tool calls*, each a tool name and its arguments written as JSON text. `tool-calling` is the step that runs them and sends the results back.

You give it the assistant message, the tool definitions you sent to the model and *handlers* (one plain function per tool name, which receives the arguments and returns a string). It checks each call against its definition, makes a few safe repairs, runs the handler and returns one `tool` message per call, in order. ==A bad call never raises==, because whatever went wrong becomes that call's content, written for the model to read.

Here are three calls from one reply. The second sent `"40"` as a string where the schema asks for an integer, so it is repaired and runs. The third gets an error the model can act on:

```
in    read_file {"path":"a.txt"}      add {"a":"40","b":2}      add {"a":"five","c":1}
out   "hello"                         "42"                      Error: ... missing required parameter "b" ...
```

## The problem

A large hosted model writes clean tool calls almost every time. A small local model often does not. It invents a tool name, drops a closing brace, writes `"3"` where the schema says the number `3`, or misspells a parameter. Code or a regex in an argument can break the JSON too, because a raw newline or a `\d` is not allowed inside a JSON string.

There are two easy ways to handle a bad call, and both go wrong:

- **Raise an exception:** The agent session ends over one typo.
- **Skip the call:** ==The model repeats the mistake==, because nobody told it what was wrong.

What works is to answer the call with an error that says exactly what was wrong and what was expected, so the model can send a corrected call on its next turn.

## Flowchart

The whole function at a glance. Each call in the reply goes round the loop once, and every problem becomes that call's result.

```flowchart
start: RUN-TOOL-CALLS(message, tools, handlers)
loop:
if: Another tool call? | no: exit
if: Unknown tool or no handler? | yes: step: Result: the names of the real tools | again
step: Parse the arguments; if that fails, repair strings and retry
if: Still not a JSON object? | yes: step: Result: the error + expected parameters | again
step: Drop null optionals, unquote numbers and booleans
if: Missing, unknown or wrong values? | yes: step: Result: every problem + parameters | again
step: Run the handler; a failure becomes the result
step: Empty: "(no output)". Too long: keep start and end
again:
end: Return one tool message per call
```

## Algorithm

The same path in words, for one call. Steps 1 to 4 happen in RUN-ONE and their line numbers refer to it; step 5 happens in RUN-TOOL-CALLS.

1. **Find:** The tool must have a definition and a handler. If not, the error lists the real tool names, so the model can pick the right one. {lines 1-2}
2. **Parse:** Read the arguments as JSON; empty means `{}`. If that fails, repair the string literals and try once more, and if it fails again, quote back what the model sent. Arguments encoded twice are decoded again. The result must be an object. {lines 3-10}
3. **Check:** Drop `null` values for parameters that are not required, and turn quoted numbers and booleans into real ones where the schema asks for them. Then report every missing, unknown or wrong value in one message. {lines 11-24}
4. **Run:** Call the handler with the repaired arguments. If it fails, its error message becomes the result, so a bug in a handler cannot end the session. {lines 25-26}
5. **Tidy:** Empty output becomes `(no output)`. Output longer than `max_result_chars` keeps its start and its end with a note between them, because errors and test summaries usually come last. {lines 3-6}

## Pseudocode

The exact version, in three parts, each with its own line numbers. REPAIR-STRINGS is the second chance for broken JSON.

```pseudocode
RUN-TOOL-CALLS(message, tools, handlers, max_chars)
 1  for each call in message.tool_calls do
 2      content ← RUN-ONE(call.name, call.arguments)
 3      if content = "" then content ← "(no output)"
 4      if length(content) > max_chars then
 5          h, t ← ⌈max_chars / 2⌉, ⌊max_chars / 2⌋
 6          content ← content[0..h) + NOTE(cut count) + content[end − t..end)
 7      append tool message (call.id, content) to results
 8  return results
```

```pseudocode
RUN-ONE(name, raw)
 1  if name has no definition or no handler then
 2      return error listing the available tools
 3  if raw is missing or blank then
 4      args ← {}                                       ▷ repair: empty means {}
 5  else
 6      args ← PARSE-JSON(raw)
 7      if parsing failed then args ← PARSE-JSON(REPAIR-STRINGS(raw))
 8      if parsing failed again then return error quoting raw[0..200)
 9      if args is a string then args ← PARSE-JSON(args)  ▷ repair: encoded twice
10  if args is not an object then return error naming its type
11  remove each key whose value is null and that is not required
12  problems ← one line per required key missing from args
13  for each key, value in args do                      ▷ none if no properties
14      if key not in properties then
15          add "unknown parameter" to problems
16          continue
17      wanted ← properties[key].type
18      if wanted ∈ {integer, number} and value matches "-?[0-9]{1,15}" then
19          value ← that number                         ▷ repair: "42" → 42
20      if wanted = boolean and value ∈ {"true", "false"} then
21          value ← that boolean                        ▷ repair: "true" → true
22      if value is not of type wanted then add type problem
23      else if value ∉ properties[key].enum then add enum problem
24  if problems ≠ [] then return all problems + expected parameters
25  try return handlers[name](args)
26  on failure return "Error: the tool <name> failed: <message>"
```

```pseudocode
REPAIR-STRINGS(text)                                ▷ changes string literals only
 1  for each character c of text, tracking whether it is inside "..." do
 2      if inside and c = "\" then
 3          if c starts a valid escape (\" \\ \/ \b \f \n \r \t \uXXXX) then copy it
 4          else write "\\"                              ▷ \d becomes \\d
 5      else if inside and c is a newline, return or tab then write its escape
 6      else write c
```

Every argument error ends with the parameter list, for example `path (string, required)`, so the model can rebuild the whole call. The check is basic checking and repair, not JSON Schema validation. It covers a small subset, namely top-level `type`, `required`, `enum` and `properties`, and ignores the rest, such as nested objects, array items, ranges, patterns and `oneOf`. ==Each tool handler must still check its own arguments.==

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Raise or report?** ==Report, always.== Every failure, including a bug in your own handler, becomes a tool result, so the loop goes on and the model gets a chance to recover. The cost is that your own bugs look like tool errors, not stack traces.
- **What about unknown parameters?** They are rejected, not ignored. A model that writes `max_line` for `max_lines` meant something. Dropped silently, the tool would run with the default and the model would believe its setting was applied.
- **One problem or all?** All at once, so the model can fix them in one turn instead of one per turn.
- **Which repairs?** Only those with one obvious meaning, namely empty arguments, arguments encoded twice, quoted numbers and booleans, `null` for an optional parameter, and broken string literals. A missing brace, a near-miss tool name or a missing parameter is not repaired, because any fix would be a guess.
- **What if `max_result_chars` is below 1?** It is an error, raised before any call runs, because zero would keep only the note. Nothing else is ever raised.
- **How much output to keep?** 8,000 characters by default, about an eighth of a 16,000-token window. The start and the end are kept, because a file starts with what matters, while compiler errors and test summaries come last.

## Use it

Send the tools to the model, then pass its reply and the same tools to `run_tool_calls`. With `01-loop/agent-loop`, this becomes its `run_tools` argument.

```python
from llm import make_llm                  # 00-start-here/client/llm.py
from tool_calling import run_tool_calls

llm = make_llm("http://localhost:8080/v1", "my-model")
tools = [{"type": "function", "function": {"name": "read_file", "description": "Read a file.",
          "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}}]
handlers = {"read_file": lambda args: open(args["path"], encoding="utf-8").read()}

messages = [{"role": "user", "content": "What is in notes.txt?"}]
reply = llm(messages, tools)
messages += [reply["message"]] + run_tool_calls(reply["message"], tools, handlers)   # then call llm again
```

## Code

The same function in three languages. Each file is complete on its own, so copy one, pass in your tools and handlers, and call it. In TypeScript a handler may return a promise; in Rust it returns `Result<String, String>`.

{{code}}

## On local models

Small models on your own machine fail in ways large hosted ones rarely do. These are the failures this function was written around.

- **The call arrives as text:** The client in `00-start-here/client` recovers `<tool_call>` blocks before this function sees the message.
- **Invented tool names:** The error lists the real tools (RUN-ONE pseudocode lines 1 and 2).
- **Code or a regex in an argument:** A raw newline or `\d` inside a string breaks the JSON. REPAIR-STRINGS escapes them and the parse is tried again (RUN-ONE pseudocode line 7).
- **Arguments that ignore the schema:** The error names each wrong parameter (RUN-ONE pseudocode lines 12 to 24).
- **Empty output:** It becomes `(no output)`, because some chat templates reject a tool message with empty content, and a model that sees nothing may call the same tool again.

## How it was tested

{{verified}}

## In real tools

Tools that deal with the same problems, and what each does. Nothing here is copied from them.

- **vLLM:** Its docs warn that in `auto` tool-choice mode arguments may not follow the schema. [Tool calling](https://docs.vllm.ai/en/latest/features/tool_calling/)
- **Claude Code:** The tools reference documents a head-and-tail excerpt of about 10,000 characters for a failing command. [Tools reference](https://code.claude.com/docs/en/tools-reference)
- **Codex CLI:** `truncate.rs` keeps the start and end of long output, with a marker between. [truncate.rs](https://github.com/openai/codex/blob/main/codex-rs/utils/string/src/truncate.rs)
- **pi:** `json-parse.ts` repairs raw control characters and invalid escapes inside JSON strings before giving up. [json-parse.ts](https://github.com/badlogic/pi-mono/blob/main/packages/ai/src/utils/json-parse.ts)
- The error wording, the exact repairs and the schema subset are our design.
