# cache-friendly-prefix

`cache-friendly-prefix` measures how much of each model request repeats the previous one, names what broke the prompt cache, and sorts tools and keys.

Known as: prompt caching (Anthropic, OpenAI), `cache_prompt` (llama.cpp server), KV-cache hit rate (Manus), cache-friendly prompts.

## What it does

A prompt cache reuses the server's work on the last request, but only for the start of the next one that is byte for byte the same. `cache-friendly-prefix` has two functions. `prefix_report(previous, current)` measures that shared start and names the first thing that broke it, such as a reordered tool list, a timestamp in the system prompt, or an earlier message that was edited. `normalise_request(request)` returns a copy with ==tools sorted by name and every JSON key in sorted order==, so the same content always gives the same bytes.

Neither calls a model or changes its input. A report on a system prompt that holds the time looks like this:

```
cause          system_changed      at  messages[0]
detail         The system message changed. The change starts in a number, often a date or a time.
previous_text  ime: 2026-12-07 10:31:05. Work in the project folder."}
current_text   ime: 2026-12-07 10:32:41. Work in the project folder."}
```

## The problem

Every turn, an agent sends the whole conversation again. With a prompt cache the server processes only what is new at the end, so a long session stays fast and, on hosted APIs, cheaper.

Small, invisible changes break it, and nothing tells you:

- **Tools in a different order:** A tool list built from a dictionary or from several tool servers can come out in a new order each turn.
- **A clock in the system prompt:** "Current time: 10:32:41" changes every request, and the system prompt sits near the very start.
- **History rewritten:** Re-formatting the arguments of an old tool call, or editing an old message, changes everything after it.

On a hosted API this shows up as fewer cached tokens on the bill. On a local server it is a long wait before every answer.

## Flowchart

The whole report at a glance. A break in the tool list is reported before anything in the messages, because tools come first in the cached prefix.

```flowchart
start: PREFIX-REPORT(previous, current)
if: Tools or messages not a list? | yes: end: Error
step: Write each tool and message as compact JSON
step: Count the tools that match from the start
if: Tool lists differ? | yes: end: Report the tool cause and where
step: Count the messages that match from the start
if: Only added or dropped at the end? | yes: end: Report no break
step: Name the cause: key order, system prompt or message
end: Report shared size, cause, place and excerpts
```

## Algorithm

The same path in words. Steps 1 and 2 prepare the two requests, steps 3 to 5 find the first break, and step 6 measures it. The second function, `normalise_request`, has its own short pseudocode block below.

1. **Check:** Each request must be an object whose `tools` and `messages` are lists. A missing or null field counts as empty, because clients often leave `tools` out. {line 1}
2. **Serialise:** Write each tool and each message as compact JSON, keeping keys in the order given, because key order is part of the bytes the server sees. {lines 2-3}
3. **Tools first:** Count the tools that are identical from the start. Anthropic documents its cache prefix as tools, then system, then messages, so any difference in the list is treated as the first break. TOOL-CAUSE says whether tools were reordered, added, removed, edited, or only had keys moved. {lines 4-7}
4. **Messages:** Count the messages that are identical from the start. If one request only adds or drops messages at the end, nothing broke. {lines 8-10}
5. **Name the cause:** A changed message with the same content once keys are sorted is a key-order break. Otherwise it is a changed system prompt or a changed earlier message. {lines 11-15}
6. **Measure:** Add up the matching items and the matching start of the first changed one, as an estimated token count. Show 60 characters of each request from 20 before the first difference. A system prompt change that starts in a digit is flagged as a likely date or time. {lines 16-22}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
PREFIX-REPORT(previous, current)
 1  if either request is not an object with list tools and messages then error
 2  At, Am ← each tool and each message of previous, as compact JSON
 3  Bt, Bm ← the same for current                   ▷ keys in the order given
 4  t ← number of leading positions i where At[i] = Bt[i]
 5  if t < max(|At|, |Bt|) then                     ▷ the tool list changed
 6      cause ← TOOL-CAUSE(previous.tools, current.tools, t)
 7      return REPORT(Bt[0..t), At[t] or "", Bt[t] or "", cause, "tools[t]")
 8  m ← number of leading positions i where Am[i] = Bm[i]
 9  if m = min(|Am|, |Bm|) then                     ▷ only added or dropped at end
10      return REPORT(Bt + Bm[0..m), "", "", "none", "")
11  if SORTED(previous.messages[m]) = SORTED(current.messages[m]) then
12      cause ← "key_order"
13  else if current.messages[m].role = "system" then cause ← "system_changed"
14  else cause ← "message_changed"
15  return REPORT(Bt + Bm[0..m), Am[m], Bm[m], cause, "messages[m]")

REPORT(shared, a, b, cause, at)
16  d ← number of leading code points where a and b agree
17  bytes ← UTF-8 length of every string in shared, plus that of b[0..d)
18  if cause = "system_changed" and a[d] and b[d] are digits then
19      add "often a date or a time" to the detail
20  s ← max(0, d − 20)
21  return cause, at, |shared|, ⌈bytes / 4⌉, ⌈size of current / 4⌉,
22         a[s..s + 60), b[s..s + 60)                ▷ the two excerpts
```

```pseudocode
TOOL-CAUSE(old, new, t)
1  if t < |old| and t < |new| then
2      if SORTED(old[t]) = SORTED(new[t]) then return "key_order"
3      if old[t].name = new[t].name then return "tool_changed"
4  if sort(names of old) = sort(names of new) then return "tools_reordered"
5  if a name in new is not in old, or |new| > |old|, then return "tool_added"
6  return "tool_removed"
```

```pseudocode
NORMALISE-REQUEST(request)
1  if request is not an object with list tools and messages then error
2  out ← a copy of request
3  sort out.tools by function name, keeping tools with equal names in order
4  return SORTED(out)                           ▷ strings such as arguments untouched
```

`SORTED(x)` is `x` as compact JSON with the keys of every object, at every depth, in sorted order. Token counts are estimates of one token per four bytes of JSON.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Compare JSON, or the prompt the server builds?** The JSON. The real prompt needs each model's chat template, which a hosted API does not expose. The request is what the agent controls, so that is where the fix goes.
- **Tools before messages?** Yes. Anthropic documents the order as tools, then system, then messages, and OpenAI counts tool definitions as part of the prefix. Some local chat templates put the system text before the tools instead, so when both changed, fix both and run the report again.
- **Report every break, or the first?** ==Only the first==. Everything after it is processed again whatever else changed, so the first break is the one that costs.
- **Sort tools by name, or keep the order they were added?** By name, which gives the same order whatever built the list. The cost is that a new tool in the middle of the alphabet breaks the cache from there.
- **Re-format tool-call arguments?** No. `arguments` is a string the model wrote, and a server that cached the reply cached those exact characters. `normalise_request` sorts object keys and never touches a string.
- **Why keep `key_order` separate?** Because its fix is only `normalise_request`, while a changed tool needs a decision.

## Use it

Wrap the call to your model, so each request is normalised and compared with the last one.

```python
from cache_friendly_prefix import normalise_request, prefix_report

last = None
def send(messages, tools):            # use this instead of llm(messages, tools)
    global last
    request = normalise_request({"messages": messages, "tools": tools})
    if last is not None:
        r = prefix_report(last, request)
        if r["cause"] != "none":
            print("cache break at", r["at"], r["detail"], r["previous_text"], "|", r["current_text"])
    last = request
    return llm(request["messages"], request["tools"])
```

## Code

The same functions in three languages. Each file is complete on its own and needs no model. In Rust, key order is only visible with serde_json's `preserve_order` feature.

{{code}}

## On local models

A local server pays for a cache break in time. These are the cases that matter most there.

- **A long wait after a small edit:** llama.cpp reuses only the common start of the prompt, so a break near the start means the whole conversation is processed again.
- **Several slots:** llama.cpp sends a request to a slot whose cached prompt is similar enough (`--slot-prompt-similarity`, default 0.10). A request that shares little starts from nothing.
- **A reply rendered differently next turn:** The server cached the reply as it generated it. If the chat template writes it back differently, reuse stops there, and `prefix_report` cannot see that. llama.cpp's `timings.cache_n` shows how many prompt tokens were really reused.
- **Arguments re-formatted by the agent:** Parsing a small model's arguments and writing them back with other spacing breaks the cache at that message. Keep the string as written.

## How it was tested

{{verified}}

## In real tools

How servers and agents document the same problem. Nothing here is copied from them.

- **llama.cpp server:** `cache_prompt` (on by default) is documented as reusing the cache from the previous request, so that only the differing suffix is processed. [server README](https://github.com/ggml-org/llama.cpp/blob/a9d9b7e28652799f30aae1dafb540fb4231bf034/tools/server/README.md)
- **Anthropic API:** The cache prefix is documented as tools, then system, then messages, and changing tool definitions invalidates all of it. It warns that some languages randomise key order in `tool_use` blocks. [Prompt caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching)
- **OpenAI API:** Documented as needing an exact prefix match, with tool names, descriptions, schemas and ordering all part of it. It advises putting timestamps at the end. [Prompt caching](https://developers.openai.com/api/docs/guides/prompt-caching)
- **Codex CLI:** OpenAI's write-up describes an early bug where MCP tools came in an inconsistent order; the source now sorts them. [Unrolling the Codex agent loop](https://openai.com/index/unrolling-the-codex-agent-loop), [tools.rs](https://github.com/openai/codex/blob/rust-v0.174.0/codex-rs/codex-mcp/src/tools.rs#L238)
- **Claude Code:** Its docs list cache breakers such as adding MCP tools or switching model, and `/usage` can name a likely cause. [Prompt caching](https://code.claude.com/docs/en/prompt-caching)
- **Manus:** Its blog calls cache hit rate the key agent metric, and warns against a timestamp at the start of the system prompt and unstable JSON key order. [Context engineering](https://manus.im/blog/Context-Engineering-for-AI-Agents-Lessons-from-Building-Manus)
