# auto-compact

`auto-compact` runs before each model call and compacts the conversation once it nears the context window limit, so the next request still fits.

Known as: `/autocompact` (Claude Code), `model_auto_compact_token_limit` (Codex CLI), auto-compaction, context overflow.

## What it does

`compact` shrinks a conversation but does not decide when; `auto-compact` decides, and calls `compact` when it is time. You call it before every model call. Most of the time the conversation is under the trigger, and it returns the messages unchanged with no model call.

Over the trigger, it keeps the current task word for word, compacts everything before it, and measures again. ==It makes at most two tries==, then stops with an error. It never changes the list you pass in, and it reports what happened:

```json
{"messages": [...], "compacted": true, "tokens_before": 7401, "tokens_after": 75}
```

## The problem

Every request has to fit the context window, and an agent's conversation grows with every tool result. An agent running on its own needs something that watches the size and acts before the limit. That is harder than it looks, for three reasons:

- **Too late is a failure:** Once the conversation is over the window, the request is refused or silently cut. The check has to run before sending, with room left over.
- **The client cannot count exactly:** Only the server knows the real token count, because only it has the tokenizer, the chat template and the tool definitions. A client can only estimate.
- **A result that is still too big causes thrashing:** If compacting leaves the conversation over the trigger, every later turn compacts again, summarising a summary and losing more.

## Flowchart

The whole function at a glance. The common path is the first exit. Under the trigger, nothing happens.

```flowchart
start: AUTO-COMPACT(messages, compact, window)
step: Trigger: 90% of the window minus the reply reserve
step: Measure: server's count plus an estimate of newer messages
if: At or under the trigger? | yes: end: Return the messages unchanged
step: Keep from the last user message, up to a quarter of the trigger
loop:
step: Compact everything before the kept tail
if: Model due to speak, ends on assistant? | yes: step: Add a "continue" user message
if: Under the trigger now? | yes: end: Return the compacted messages
if: Already kept nothing? | yes: end: Error: still too big
step: Try again, keeping nothing
again:
```

## Algorithm

The same path in words. Steps 1 to 3 decide whether to compact, step 4 decides what to keep, and steps 5 and 6 compact and check the result.

1. **Trigger:** Subtract the room reserved for the reply from the window, and compact above 90% of what is left. A caller may pass its own number, but never one above that room. {lines 1-4}
2. **Measure:** If the server reported a token count for the last request, use it for the messages it saw and estimate only newer ones. Without a count, estimate everything at four bytes per token, plus four per message for role markers. {lines 5-9}
3. **Check:** At or under the trigger, return the messages unchanged. No model call is made. {line 10}
4. **Choose the tail:** Keep the messages from the last user message on, because they are the request being worked on and every tool result since. Cap them at a quarter of the trigger, and never start on a tool result whose call would be summarised. {lines 11-18}
5. **Compact:** Call `compact` with that many messages to keep. If the model was due to speak and the result ends on an assistant message, add a "continue" user message to hand the turn back. {lines 19-22}
6. **Measure again:** Under the trigger, return it. Otherwise try once more keeping nothing, then stop with an error. {lines 23-25}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
AUTO-COMPACT(messages, COMPACT, window, reserve, trigger, usage, sent)
 1  room ← window − reserve                     ▷ reserve is kept for the reply
 2  if room ≤ 0 then error
 3  if trigger is not given then trigger ← ⌊room × 9 / 10⌋
 4  trigger ← min(trigger, room)
 5  size[i] ← ⌈utf8_bytes(messages[i]) / 4⌉ + 4 for each i    ▷ the estimate
 6  before ← Σ size, hidden ← 0
 7  if usage.prompt_tokens is a number and 0 < sent ≤ length(messages) then
 8      hidden ← max(0, usage.prompt_tokens − Σ size[0..sent))  ▷ tools, template
 9      before ← usage.prompt_tokens + Σ size[sent..end)    ▷ count + newer ones
10  if before ≤ trigger then return messages, not compacted

11  s ← number of system messages at the start
12  u ← index of the last user message at s or later, else length(messages)
13  c ← length(messages), tail ← 0
14  while c > u and tail + size[c − 1] ≤ ⌊trigger / 4⌋ do
15      c ← c − 1, tail ← tail + size[c]
16  while c < length(messages) and messages[c].role = "tool" do
17      c ← c + 1                               ▷ a kept tool result needs its call
18  keep ← 0 if c ≤ s else length(messages) − c

19  for each k in [keep, 0] (only [0] if keep = 0) do
20      result ← COMPACT(messages, k)
21      if messages ends on user or tool and result ends on assistant then
22          result ← result + [user: CONTINUE]  ▷ hand the turn back
23      after ← Σ size(result) + hidden
24      if after ≤ trigger then return result, compacted
25  error "still after tokens ... not compacting again"
```

Two inputs need a word:

- `sent` is how many messages the request behind `usage` held. More than exist now means the count is stale, and it is ignored (line 7).
- `hidden` is what the estimate cannot see, namely tool definitions and the chat template. They remain after compacting, so line 23 adds them back.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Fraction or token count?** Tokens; default 90% of the room, as in Codex. What must stay free is really an amount, namely the next tool result and the reply.
- **Whose count to trust?** The server's `prompt_tokens` for the messages it saw, plus an estimate of newer messages, as in pi and opencode. The byte estimate can under-count, the dangerous direction.
- **How much to keep word for word?** From the last user message on, capped at a quarter of the trigger. The cap stops one huge tool result filling the window, and leaves the result well under the trigger.
- **How many tries?** ==Two, and the second keeps nothing==, which is the smallest result `compact` can make. If that still does not fit, compacting again would only summarise a summary.
- **Measure after compacting?** Yes, because `compact` promises no length. The measure is an estimate, not a model call.
- **How much output room?** The summary request needs output room too, because a summary cut off at the output limit makes `compact` raise. A 2,048-token reserve suits 8K to 32K windows; pi reserves 16,384, the Cline SDK 8,192.

## Use it

Call it at the top of the agent loop, passing the `usage` of the previous reply and how many messages that request held.

```python
from llm import make_llm                 # 00-start-here/client/llm.py
from compact import compact              # 02-context/compact/compact.py
from auto_compact import auto_compact

llm = make_llm("http://localhost:8080/v1", "my-model")
summarise = lambda m, k: compact(m, llm, keep_last=k)
usage, sent = None, 0
while True:
    messages = auto_compact(messages, summarise, 16000, usage=usage, usage_messages=sent)["messages"]
    reply = llm(messages, tools)
    usage, sent = reply["usage"], len(messages)
    messages.append(reply["message"])    # ... run tools, stop when done
```

On the "still too big" error, the caller decides what to do, such as starting a new session, using a bigger window or shortening the system prompt.

## Code

The same function in three languages. Each file is complete on its own and takes your `compact` as an argument.

{{code}}

## On local models

Small models and the servers that run them bring problems of their own. These are the ones this function works around.

- **No usage reported:** Some servers return no `usage`. `auto-compact` falls back to the estimate.
- **Low estimate for code and non-English text:** Some tokenizers need more tokens per byte than assumed. Pass `usage` whenever you have it.
- **Ending on the model's own message:** A compacted conversation can end on an assistant message, and small models then stop. A "continue" user message hands the turn back (pseudocode line 22).
- **A tool result without its call:** Chat templates reject it. The kept tail never starts with a tool result (pseudocode lines 16 and 17).
- **Prompt cache lost:** llama.cpp reprocesses the whole prompt after each compaction, so compact rarely.

## How it was tested

{{verified}}

## In real tools

Tools that solve the same problem, and what each does differently. Nothing here is copied from them.

- **Claude Code:** On 1M-context models the default auto-compact window is documented as 400K, compacting at about 367K; `/autocompact [auto|<tokens>]` or `CLAUDE_CODE_AUTO_COMPACT_WINDOW` (minimum 100K) changes it. After compacting, the docs list what is loaded again. [Context window](https://code.claude.com/docs/en/context-window)
- **Claude Code:** Documented to stop with an error after a few failed attempts instead of looping. [How Claude Code works](https://code.claude.com/docs/en/how-claude-code-works)
- **Codex CLI:** `model_auto_compact_token_limit` sets the trigger. [Configuration reference](https://developers.openai.com/codex/config-reference)
- **Codex source:** Defaults to 90% of the window; a configured limit cannot raise it. [openai_models.rs](https://github.com/openai/codex/blob/ba6b1388d76499e7b6e45fd86ac5e6904bdc27a9/codex-rs/protocol/src/openai_models.rs)
- **pi:** Compacts above the window minus `reserveTokens` (16,384); keeps 20,000 recent tokens, never cut at a tool result. [compaction.md](https://github.com/earendil-works/pi/blob/bac24f052b9b18d694848e9fb0ba342955eb3745/packages/coding-agent/docs/compaction.md)
