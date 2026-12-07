# effort

`effort` turns one effort level (off, fast, low, medium or high) into the request fields that control thinking and output length on your server.

Known as: `/effort` (Claude Code), `model_reasoning_effort` (Codex CLI), `--reasoning-effort` and `--thinking-tokens` (Aider), `reasoning_effort` (OpenAI API), thinking budget, reasoning effort.

## What it does

A reasoning model writes hidden "thinking" before its answer, and each server switches it in its own way. `effort` returns the extra fields to merge into the chat request, so one level works on OpenAI, llama.cpp, vLLM, Ollama and LM Studio.

- It returns `{"fields", "thinking", "thinking_budget", "clamped"}`. Only `fields` goes into the request body.
- It sets the output limit and keeps `answer_tokens` (1,024 by default) free for the answer after the thinking.
- `check_reply` turns the reply a thinking model leaves when it runs out of room into a clear error.

The fields sent for each level are below. `off` and `fast` differ only on a model that always thinks.

| Server | `off`, `fast` | `low`, `medium`, `high` | Output limit | Source |
|---|---|---|---|---|
| OpenAI | `reasoning_effort: "none"` | `reasoning_effort` | `max_completion_tokens` | documented |
| llama.cpp | `chat_template_kwargs.enable_thinking: false`, `reasoning_budget_tokens: 0` | `enable_thinking: true`, `reasoning_effort`, `reasoning_budget_tokens` | `max_tokens` | docs and source |
| vLLM | `chat_template_kwargs.enable_thinking: false` | `enable_thinking: true`, `reasoning_effort`, `thinking_token_budget` | `max_tokens` | documented |
| Ollama | `reasoning_effort: "none"` | `reasoning_effort` | `max_tokens` | documented |
| LM Studio | `reasoning_effort: "none"` | `reasoning_effort` | `max_tokens` | field documented, values not |

No row has been ==run against a real server== yet. What this project has tested is the llama.cpp server-wide pair `--reasoning off --reasoning-budget 0`, which the llama.cpp `off` row repeats per request.

## The problem

Without one mapping, an agent that lets the user pick an effort level breaks as soon as the server changes.

- **Each server reads a different field:** llama.cpp and vLLM also need a chat-template switch and their own budget field. A field a server does not know is usually ignored, so thinking stays on.
- **Thinking eats the answer:** Thinking counts against the same output limit as the answer, so a small model can spend it all and return nothing.
- **Some models cannot obey:** A model with no thinking mode cannot think harder, and some models always think, so "off" cannot be honoured.

## Flowchart

The whole function at a glance. Four checks can stop it early, and the rest only adds fields.

```flowchart
start: EFFORT(level, server, max_output, answer_tokens, mode)
if: Unknown name or bad number? | yes: end: Error
if: Answer bigger than the output? | yes: end: Error
if: "off" on a model that always thinks? | yes: end: Error that points to "fast"
step: Decide whether the model thinks, and at which level
if: Thinking with no room left to think? | yes: end: Error
if: Thinking? | yes: step: Budget = level budget or the room left, if smaller
step: Add this server's thinking switches, if the model has any
step: Add the output limit (max_completion_tokens on OpenAI)
end: Return fields, thinking, budget and clamped
```

## Algorithm

The same path in words. Steps 1 to 4 run before the request, and step 5 after it.

1. **Check:** Unknown names, limits below 1, and an `answer_tokens` larger than `max_output` are errors, because a typo must not become a default. {lines 1-3}
2. **Decide:** The model thinks if it always does, or if it can and the level is low, medium or high. On a model that always thinks, `off` is an error and `fast` becomes `low`. {lines 4-6}
3. **Budget:** The thinking budget is the level's size or the room left after the answer, whichever is smaller, and `clamped` says when it was cut. No room at all is an error. {lines 7-12}
4. **Write the fields:** Add this server's thinking switches, none for a model without thinking, then the output limit under the server's name for it. {lines 13-25}
5. **Check the reply:** After the request, `check_reply` raises an error if there is thinking but no answer, or an answer cut off after thinking. {lines 26-32}

## Pseudocode

The exact version. Line numbers run on through the three blocks, so the rest of the page can refer to them.

```pseudocode
EFFORT(level, server, max_output, answer_tokens, mode)
 1  if level, server or mode is not a known name then error
 2  if max_output < 1 or answer_tokens < 1 then error
 3  if answer_tokens > max_output then error            ▷ the answer cannot fit
 4  if level = "off" and mode = "always" then error     ▷ suggests "fast" instead
 5  thinking ← mode = "always" or (mode = "optional" and level ∉ {off, fast})
 6  named ← "low" if level ∈ {off, fast}, else level
 7  budget, clamped ← 0, false
 8  if thinking then
 9      room ← max_output − answer_tokens
10      if room < 1 then error                           ▷ no room to think
11      budget ← min(BUDGET[named], room)                ▷ 1,024, 4,096 or 16,384
12      clamped ← room < BUDGET[named]
13  if mode = "none" then fields ← { }                  ▷ only the output limit
14  else fields ← SERVER-FIELDS(server, thinking, named, budget)
15  fields[LIMIT-NAME(server)] ← max_output   ▷ max_completion_tokens on OpenAI
16  return (fields, thinking, budget, clamped)
```

```pseudocode
SERVER-FIELDS(server, thinking, named, budget)
17  if server ∈ {openai, ollama, lmstudio} then
18      return {reasoning_effort: named if thinking, else "none"}
19  fields ← {chat_template_kwargs: {enable_thinking: thinking}}
20  if thinking then fields.reasoning_effort ← named
21  if server = "llama.cpp" then
22      fields.reasoning_budget_tokens ← budget          ▷ 0 when off: both switches
23  else if thinking then
24      fields.thinking_token_budget ← budget            ▷ vLLM
25  return fields
```

```pseudocode
CHECK-REPLY(reply)
26  text ← reply.content without surrounding spaces
27  unclosed ← text starts with "<think>" and holds no "</think>"
28  answered ← (text ≠ "" and not unclosed) or reply has tool calls
29  thought ← unclosed or reply.reasoning is not blank
30  if reply.finish_reason = "length" and not answered then error   ▷ no answer
31  if reply.finish_reason = "length" and thought then error        ▷ answer cut off
32  if not answered and thought then error                ▷ stopped after thinking
```

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Fields, or a new client?** Fields, because every agent already sends requests and merging a few keys is the smallest change. Merge `chat_template_kwargs` one level deep if you send other template switches.
- **Why two switches for `off` on llama.cpp?** A ==budget of 0 alone== stopped gemma-4 with an empty answer in this project's tests. The pair mirrors `--reasoning off --reasoning-budget 0`, the setting behind every result on this site.
- **Clamp, or error, when the budget does not fit?** Clamp while any room is left, because the answer keeps its full `answer_tokens` and `high` stays usable in a small window. No room at all is an error, because a zero budget is the failure above.
- **What does `fast` mean?** The least thinking the model allows, never an error by itself. Claude Code and Codex CLI document their fast options as a quicker serving tier at a higher price, which local servers do not have.
- **Why is `off` an error on a model that always thinks?** A caller who asks for `off` often depends on it, so quietly thinking would bring the failure back.
- **What does a model with no thinking mode get?** Only the output limit. Any level is accepted, so a saved preference survives a model switch.
- **How big is each level?** 1,024, 4,096 and 16,384 thinking tokens, our own choice.

## Use it

The project's client sends a fixed body, so this example posts the request itself and uses the client's `normalise` for the reply.

```python
import json, urllib.request
from effort import effort, check_reply
from llm import normalise                          # 00-start-here/client/llm.py

settings = effort("low", "llama.cpp", max_output=4096)
body = {"model": "my-model", "messages": messages, **settings["fields"]}
request = urllib.request.Request("http://localhost:8080/v1/chat/completions",
                                 json.dumps(body).encode(), {"Content-Type": "application/json"})
with urllib.request.urlopen(request) as response:
    reply = normalise(json.load(response), {"calls": 0})
check_reply(reply)                                 # raises if thinking left no answer
```

## Code

The same function in three languages. Each file is complete on its own, so copy one, merge its fields into your request, and check the reply.

{{code}}

## On local models

Small reasoning models fail in ways large hosted ones rarely do. This function was written around these.

- **Thinking eats the whole output:** On Qwen3.5 2B (llama.cpp, thinking on, 2,048-token limit), every token went to reasoning and the content came back empty. `effort` keeps `answer_tokens` free where the server caps thinking, and `check_reply` names the problem (pseudocode line 30).
- **A budget of 0 alone gives an empty answer:** With a system message and tools, gemma-4 opened its thought block and was stopped at once. `off` also switches thinking off in the template (pseudocode line 19), and `check_reply` catches the rest (pseudocode line 32).
- **Thinking left in the text:** A reply cut off mid-thought can hold `<think>` with no closing tag. That counts as thinking, not as an answer (pseudocode line 27).
- **Servers that cannot cap thinking:** OpenAI, Ollama and LM Studio take only a level, so there `check_reply` is the safety net.

## How it was tested

The scripted cases check the exact fields each request carries. The one real-model case has not been run yet.

{{verified}}

## In real tools

How others document the same choice. Nothing here is copied from them.

- **Claude Code:** `/effort` is documented with levels from `low` to `max`, falling back to the highest level the model supports. Fast mode is documented as the same model, faster, at a higher cost. [Model configuration](https://code.claude.com/docs/en/model-config), [fast mode](https://code.claude.com/docs/en/fast-mode)
- **Codex CLI:** `model_reasoning_effort` is documented with levels that depend on the model, and `service_tier = "fast"` as mapping to the request value `priority`. [Config reference](https://learn.chatgpt.com/docs/config-file/config-reference)
- **Aider:** `--reasoning-effort` and `--thinking-tokens` (`0` turns thinking off) are documented, and a setting the model does not accept as ignored with a warning. [Reasoning models](https://aider.chat/docs/config/reasoning.html)
- **opencode:** Variants are documented as named options for one model, often reasoning effort or token budgets. [Models](https://opencode.ai/docs/models/)
- **OpenAI API:** `reasoning_effort` is documented from `none` to `max`, not every model taking every value, and `max_completion_tokens` as counting reasoning tokens. [Chat reference](https://developers.openai.com/api/reference/resources/chat), [reasoning guide](https://developers.openai.com/api/docs/guides/reasoning)
- **The servers:** llama.cpp documents `chat_template_kwargs` and `reasoning_effort`, and reads `reasoning_budget_tokens` in its source. vLLM documents `thinking_token_budget`, Ollama `reasoning_effort`, and LM Studio's changelog adds `reasoning_effort` in 0.4.8. [llama.cpp server](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md), [server-common.cpp](https://github.com/ggml-org/llama.cpp/blob/56354d960f6da37d0de1d52f3cc5254b24298423/tools/server/server-common.cpp), [vLLM](https://docs.vllm.ai/en/latest/features/reasoning_outputs.html), [Ollama](https://docs.ollama.com/api/openai-compatibility), [LM Studio 0.4.8](https://lmstudio.ai/changelog/lmstudio/lmstudio-v0.4.8)
