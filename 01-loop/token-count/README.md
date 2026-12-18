# token-count

`token-count` estimates a request's token count and how full the context window is without the model's tokenizer, to decide when to compact.

Known as: `/context` (Claude Code), token usage in `/status` (Codex CLI), token estimation, context window usage.

## What it does

An agent sends the whole conversation to the model on every turn, and a request larger than the model's context window fails. So before each request the agent needs to know how big that request is. `token-count` gives that number without the model's tokenizer, using three functions:

- **`count_tokens`:** Returns ==one integer, the estimated size of the whole request==, messages and tool definitions together.
- **`context_report`:** Splits the same total by kind and adds the free space, the percentage used and the three largest messages.
- **`calibrate`:** Turns the server's real `usage` number into a correction factor for later estimates, kept between 0.5x and 2x.

None of them calls a model. Below is the report for a test conversation in a 1,000-token window. The tool results are the largest part:

```
system 14, tools 44, user 133, assistant 116, tool_calls 9, tool_results 256
total 572, free 428, percent 57
```

## The problem

A model reads text as *tokens*: short words, pieces of longer words and punctuation. The context window is measured in tokens, so to know how full it is, an agent has to count them. That is harder than it sounds:

- **An exact count needs the model's own tokenizer:** Each model has its own, and many local servers cannot give you one through the API the agent uses. llama.cpp's server can count tokens, but Ollama's OpenAI route cannot.
- **The server's own count comes too late:** It arrives with the reply, and only covers what was sent in that request.

But the decision is coarse (compact, warn or carry on). A rough count with ==no tokenizer== is enough to tell 40% from 95%, and when the server does report its count, the estimate can be corrected with it.

## Flowchart

The whole of `context_report` at a glance. `count_tokens` is the estimate step on its own, without the report.

```flowchart
start: CONTEXT-REPORT(messages, tools, window, usage, usage_messages)
if: Window not a positive integer? | yes: end: Error
step: Estimate every message and the tool definitions
if: Server gave a prompt size for the first n messages? | yes: step: Scale the estimate to match the server's count
step: Sort each message into its kind
step: Total = server count + estimate of messages after n, or the sum of the kinds
step: Work out free space, percent and three largest
end: Return kinds, total, free, percent, largest
```

## Algorithm

The same path in words. Line numbers refer to CONTEXT-REPORT in the pseudocode below.

1. **Check:** The window must be a positive integer, otherwise there is nothing to measure against. {line 1}
2. **Estimate:** Estimate every message and the tool definitions once. A piece of text costs its UTF-8 bytes divided by 4, rounded up, and each message adds 4 for its role and template markers. COUNT-TOKENS lines 1 to 5 give the full rule. {line 2}
3. **Trust the server:** If the server reported `prompt_tokens` for the first n messages, compare it with the estimate for those messages and scale every estimate by the ratio. The server's count is exact, so it wins over any guess. {lines 3-5}
4. **Sort:** Add each message to its kind by role. Tool calls move out of the assistant message that carries them into a kind of their own. {lines 6-9}
5. **Total:** With a server count, the total is that count plus the estimate of the messages added after it. Without one, it is the sum of the kinds. {line 10}
6. **Report:** Work out the free space, which never goes below 0, the percentage used and the three largest messages. {lines 11-13}

## Pseudocode

The exact version, as three functions. COUNT-TOKENS is what `count_tokens` does; CONTEXT-REPORT uses the same counting and adds the server's figure.

```pseudocode
COUNT-TOKENS(messages, tools, calibration)
 1  T(x) ← ceil(utf8 bytes of x / 4) if x is a string, else 0
 2  total ← SCALE(sum of T(json(tool)) for each tool in tools)
 3  for each m in messages do
 4      own ← 4 + T(m.content) + T(m.tool_call_id)       ▷ 4 = role and markers
 5      calls ← sum of T(id) + T(name) + T(arguments) over m.tool_calls
 6      total ← total + SCALE(own + calls)
 7  return total

SCALE(n)    if calibration is none then n else (n × calibration + 500) div 1000

CONTEXT-REPORT(messages, tools, window, usage, calibration, n)
 1  if window ≤ 0 then error
 2  raw ← the (own, calls) pair of every message, and the tool tokens
 3  n ← n, or length(messages) if n = 0         ▷ messages the usage covered
 4  if usage.prompt_tokens > 0 and n ≤ length(messages) then   ▷ server wins
 5      calibration ← CALIBRATE(raw of tools and first n, prompt_tokens), none if that raw is 0
 6  for each message m, with index i do
 7      size ← SCALE(own + calls),  calls_size ← SCALE(calls)
 8      kind[role of m] += size − calls_size       ▷ other roles count as user
 9      kind[tool_calls] += calls_size
10  total ← prompt_tokens + SCALE of raw[n..], or the sum of all kinds
11  free ← max(0, window − total),  percent ← total × 100 div window
12  largest ← 3 biggest sizes, ties by lower i
13  return kinds, total, free, percent, largest

CALIBRATE(estimated, reported)
1  if estimated ≤ 0 or reported ≤ 0 then error
2  r ← (reported × 1000 + estimated div 2) div estimated     ▷ per-mille
3  return min(2000, max(500, r))               ▷ one bad sample cannot skew
```

`SCALE` is applied to each message and to the tool definitions separately, rounding half up, so the parts of the report add up to the total. Without a calibration it changes nothing.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Why bytes divided by four?** ==Cheap, no data files, same integer in every language.== Tokenizers average roughly four characters per token for English text and code, and Codex CLI's source uses the same rule. Code with many short symbols runs low, so keep a margin.
- **Why bytes, not characters?** Tokenizers work on bytes underneath, and text outside plain English usually takes more tokens per character. Counting bytes charges it more. For example, `😀` is 4 bytes and a Japanese character 3.
- **Why calibrate?** The server's `prompt_tokens` is exact for what it was sent, template included. `calibrate` turns it into a per-mille ratio (1180 means the server counted 18% more), clamped to 500..2000 so that one odd sample, such as a truncated prompt, cannot skew later estimates.
- **Why `usage_messages`?** The server's count covers the request it answered. It leaves out its own reply and anything added since, so the reported number alone reads low, which is the wrong direction for deciding when to compact. `usage_messages` says how many messages that request held, and the messages after them are estimated. Left at 0, `usage` must belong to a request of exactly these messages (see `llms.txt`).
- **What if the window is too small?** `free` stops at 0 and `percent` passes 100, so the overflow stays visible while `free` is still safe to use as a budget. Everything is integer arithmetic, so all three languages print the same numbers.

## Use it

Estimate before the first request, then pass the server's `usage` once a reply has come back. Some servers leave `usage` out, so check for it first.

```python
from llm import make_llm          # 00-start-here/client/llm.py
from token_count import count_tokens, context_report, calibrate

llm = make_llm("http://localhost:8080/v1", "my-model")
messages = [{"role": "system", "content": "You are a coding assistant."},
            {"role": "user", "content": "Explain this stack trace: ..."}]

guess = count_tokens(messages, tools=None)
reply = llm(messages)
if reply["usage"]:                                  # servers may omit it
    ratio = calibrate(guess, reply["usage"]["prompt_tokens"])
    report = context_report(messages, None, 16000, usage=reply["usage"], usage_messages=len(messages))
    print(report["percent"], "% used")
```

## Code

The same functions in three languages. Each file is complete on its own and imports nothing else from this project, so copy one and call it.

{{code}}

## On local models

Local servers and small windows bring problems hosted models rarely have. These are the ones this function was written around.

- **No `usage` in the reply:** Some servers leave it out, and the client then returns none. The estimate is the fallback. Ollama's OpenAI route has no token-count endpoint either.
- **A small window:** With a window of 4,000 to 16,000 tokens, an error of, for example, 20% matters. ==Calibrate after the first reply.==
- **Broken arguments or `null` content:** Tool arguments are counted as text and never parsed, so broken JSON cannot make the count fail. Missing or `null` content counts as empty.
- **Different chat templates:** Each adds its own markers around every message. The flat 4 per message is a guess, and calibration absorbs the difference.

## How it was tested

{{verified}}

## In real tools

Tools and servers that measure the same thing, and how each does it. Nothing here is copied from them.

- **Claude Code:** `/context` is documented as showing what is using the context window. [Commands](https://code.claude.com/docs/en/commands)
- **Codex CLI:** `/status` is documented as showing token usage. [Slash commands](https://developers.openai.com/codex/cli/slash-commands)
- **llama.cpp server:** Its README documents a `/tokenize` endpoint. [Server README](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md)
- **Codex CLI source:** `ceil(bytes / 4)`, 4 bytes per token. [truncate.rs](https://github.com/openai/codex/blob/main/codex-rs/utils/string/src/truncate.rs)
- **pi source:** Last reported usage plus an estimate of later messages; 3.5 characters per token. [estimate.ts](https://github.com/badlogic/pi-mono/blob/main/packages/ai/src/utils/estimate.ts)
- **Gemini CLI source:** 1.5 tokens per non-ASCII character, 5 per message. [tokenCalculation.ts](https://github.com/google-gemini/gemini-cli/blob/main/packages/core/src/utils/tokenCalculation.ts)
