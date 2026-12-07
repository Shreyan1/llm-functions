# model-switch

`model-switch` wraps several models into one model function, so an agent can change model between turns and fall back to another when one fails.

Known as: `/model` (Claude Code, Codex CLI, Aider, Goose), `/models` (opencode), `--fallback-model` (Claude Code), fallbacks (LiteLLM), model failover.

## What it does

`model_switch` takes named model functions, each an `llm(messages, tools)` like the client's, and returns ==one `llm` that the agent loop uses unchanged==. A small `session` dictionary, kept by you, holds its state.

- **Switch:** Set `session["active"]`, or pass the user's `/model NAME` to `model_command`, and the next call goes to that model. The conversation carries over, minus reasoning another model wrote.
- **Fall back:** When the active model is unreachable, overloaded, missing or cannot take tools, the same request goes to the next model. Each is tried at most once per call.
- **Report:** Every reply carries `"model"`, the name of the model that wrote it, and `session["log"]` keeps the last 20 fallbacks.

```
models  big (local, 9B), small (local, 2B), hosted
turn 1  big answers                                     reply["model"] = "big"
turn 2  big: cannot reach ... timed out; small answers  log: {"model": "big", "kind": "unreachable"}
turn 3  big answers again (each call starts at the active model)
```

## The problem

An agent tied to one model stops when that model does, and a long session often outlives the model it started with.

- **One model goes away:** A local server restarts or runs out of memory, or a hosted API returns 429 (too many requests). Without a fallback the turn fails.
- **The user wants another model mid-task:** A hard step needs a bigger model. Starting a new session loses the work so far.
- **Old turns hold model-specific text:** Some clients keep thinking in `reasoning_content` or as `<think>` text. Another model reads it as part of the answer, yet DeepSeek with tools needs its own copy back untouched.

## Flowchart

One call to the wrapped `llm` at a glance. It is a loop over the models, at most one try each.

```flowchart
start: LLM(messages, tools), the wrapped model
step: Order the models, the active one first
if: History got shorter? | yes: step: Credit what is left to the last model
loop:
if: Models left to try? | no: exit
step: Leave out reasoning another model wrote
step: Call this model
if: Answered? | yes: end: Record who wrote it, return the reply
if: Another model could help? | no: end: Pass the error on unchanged
step: Add a record to the log
again:
end: Error, every model failed
```

## Algorithm

The same path in words. Switching happens between calls, when you or `model_command` set `session["active"]`.

1. **Order:** The active model goes first, then the others in the order given. A fixed order makes the log easy to read. {lines 1-3}
2. **Notice a rewrite:** The session remembers where each model's messages start. A shorter conversation means compaction or a rewind moved them, so what is left is credited to the model that answered last. {lines 4-5}
3. **Clean for the model:** Assistant messages another model wrote lose their reasoning fields and `<think>` text. A model's own messages go back as it wrote them. {lines 7, 26-30}
4. **Call and classify:** If the model raises an error, its text decides whether another model could do better. If not, the error passes on unchanged; if so, it is logged and the next model is tried. {lines 8-13, 19-25}
5. **Record the answer:** Note where the reply will go and who wrote it, then return it with `"model"` added. {lines 14-17}
6. **Give up:** When every model failed in a retryable way, raise one error listing each failure. {line 18}

## Pseudocode

The exact version. Line numbers on this page refer to the first block, the wrapped `LLM` and its two helpers.

```pseudocode
LLM(messages, tools)             ▷ the model MODEL-SWITCH(models, session) returns
 1  if session.active is not the name of a model then error
 2  order ← the active model, then the other models in the order given
 3  session.calls ← session.calls + 1; failed ← empty list
 4  if length(messages) < session.length then           ▷ compacted or rewound
 5      session.owners ← [(0, session.answered)]
 6  for each (name, llm) in order do
 7      request ← FOR-MODEL(messages, session.owners, name)
 8      reply ← llm(request, tools)
 9      if that raised an error e then
10          kind ← CLASSIFY(text of e)
11          if kind = none then raise e unchanged        ▷ it would fail anywhere
12          add (session.calls, name, kind, e) to session.log, keep the last 20
13          add name and e to failed; continue with the next model
14      if session.owners is empty or its last model ≠ name then
15          add (length(messages), name) to session.owners  ▷ name writes here
16      session.answered ← name; session.length ← length(messages)
17      return reply with model ← name
18  error "every model failed: " + failed

CLASSIFY(text)
19  if text starts with "cannot reach" or "cannot read the response" then
20      return "unreachable"                       ▷ refused, DNS, timeout
21  if text does not start with "HTTP " then return none  ▷ a bad reply or a bug
22  if text holds "does not support tools" or "tools param requires" then
23      return "no_tools"
24  s ← the status after "HTTP "; if s = 404 then return "not_found"
25  if s is 408, 429 or 5xx then return "overloaded" else return none

FOR-MODEL(messages, owners, name)
26  for each message m at position i in messages do
27      owner ← the model of the last owners entry that starts at or before i
28      if m is from the assistant and owner is known and owner ≠ name then
29          m ← m without reasoning fields and without <think>…</think> text
30  return the messages
```

```pseudocode
MODEL-COMMAND(text, models, session)
1  words ← text split at white space
2  if words is empty or words[0] ≠ "/model" then return none
3  if words = ["/model"] then return the active model and the names
4  wanted ← the other words; if not a name then return "Unknown model" + names
5  session.active ← wanted; return "Now using " + wanted
```

`MODEL-COMMAND` is the optional way to switch. The phrase test on line 22 ignores case, and stored error text is clipped to 200 characters.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **How are retryable errors told apart?** By the client's error text, which has two shapes. `cannot reach ...` covers a refused connection, a failed DNS lookup and a timeout. `HTTP <status>: <body>` covers every other failed answer. ==A 400 is about the request==, so every model would refuse it, and it passes on unchanged. So do 401 and 403, because a wrong key is a setup mistake to fix, not to hide.
- **Why fall back on some 400s?** Ollama refuses tools for a model without tool support with a 400 saying "does not support tools", and llama.cpp without `--jinja` with a 500 saying "tools param requires". Both are about that model, so both are matched by phrase.
- **Does a fallback change the active model?** No. The next call starts at the active model again, because a 429 or a restart is usually short and the user chose that model. The log shows one that keeps failing.
- **Strip reasoning always, or only across models?** Only across models. The Qwen3 model card asks that earlier turns hold only the final answer, but DeepSeek's thinking mode with tools returns a 400 unless its `reasoning_content` comes back. So the session tracks who wrote what.
- **Who keeps the state?** You do, in `session`, so you can show the active model and save it with the conversation. It is the one argument the wrapper changes.

## Use it

Build one client per model, wrap them, and give the wrapper to the agent loop. Pass anything the user types to `model_command` first.

```python
from llm import make_llm                 # 00-start-here/client/llm.py
from agent_loop import agent_loop        # 01-loop/agent-loop
from model_switch import model_switch, model_command

models = [("qwen-9b", make_llm("http://localhost:8081/v1", "qwen-9b", timeout=60)),
          ("qwen-2b", make_llm("http://localhost:8082/v1", "qwen-2b", timeout=60))]
session = {"active": "qwen-9b"}
llm = model_switch(models, session)
note = model_command(user_text, models, session)   # "/model qwen-2b" switches; None if not a command
if note is None:
    out = agent_loop(messages + [{"role": "user", "content": user_text}], llm, tools, run_tools)
```

## Code

The same function in three languages. Each file is complete on its own, so copy one, pass in your models, and call it.

{{code}}

## On local models

Local servers fail in ways a fallback can help with, and a few it cannot.

- **A slow server holds the turn:** The client waits 600 seconds before a timeout counts as unreachable. Give each local client a shorter `timeout`.
- **A model still loading:** llama.cpp answers 503 "Loading model" until it is ready. That counts as overloaded, so the next model answers.
- **A model without tool support:** The Ollama and llama.cpp errors above fall back (pseudocode lines 22 and 23). A model that silently ignores its tools gives no error, so nothing here can notice.
- **A prompt too long for this model:** llama.cpp returns 400 when the request exceeds its context. That passes on unchanged, because compaction is the fix.

## How it was tested

{{verified}}

## In real tools

How other tools document switching and falling back. Nothing here is copied from them.

- **Claude Code:** `/model` is documented as switching at once, and `--fallback-model` or the `fallbackModel` setting as a chain used when the primary is overloaded or unavailable, for that turn only. Rate-limit and transport errors are documented as not triggering it. This function falls back on both, because its models usually live on different servers. [Model configuration](https://code.claude.com/docs/en/model-config)
- **Codex CLI:** `/model` is documented as choosing the active model and its reasoning effort; the page describes no fallback. [Slash commands](https://learn.chatgpt.com/docs/cli/slash-commands/)
- **Aider:** `/model` is documented as switching the main model, and `--weak-model` as a second model for commit messages and history summaries. No fallback option is listed. [In-chat commands](https://aider.chat/docs/usage/commands.html), [Options](https://aider.chat/docs/config/options.html)
- **opencode:** `/models` is documented as choosing a model for the current session without changing the configuration. Its only documented fallback is to the newest available model when the configured one is not available. [Models](https://opencode.ai/docs/models/)
- **Goose:** `/model` is documented as changing models without losing the session, on the same provider or another. [Multi-model configuration](https://goose-docs.ai/docs/guides/multi-model/)
- **LiteLLM:** Its router documents fallbacks tried in order, with separate lists for context-window and content-policy errors, and a short cooldown for a deployment after a 429. [Reliability](https://docs.litellm.ai/docs/proxy/reliability), [Routing](https://docs.litellm.ai/docs/routing)
