# agent-loop

`agent-loop` calls the model, runs the tools it asks for, feeds results back and repeats until it answers or a stop condition is met.

Known as: agent loop, tool-use loop.

## What it does

A language model on its own can only write text. It cannot open a file or run a command. What it can do is reply with a *tool call*, a request such as "run `read_file` with the path `settings.txt`". Your program runs it, adds the result to the conversation as a `tool` message, and calls the model again. The model reads the result and either asks for another tool or writes its answer. `agent-loop` is that cycle, written once, with the exits it needs.

You give it the conversation so far, a model, the tool definitions and `run_tools`, a function that runs the tool calls of one reply. It returns the new conversation, the number of model calls it made (*turns*) and a `stop_reason` that says why it stopped. Whatever the reason, ==the returned conversation is valid to send again==, so you can add a user message and carry on.

A short session. After the question, each row is one model call:

```
user        Workers in settings.txt, plus 5?
assistant   read_file settings.txt    tool   workers = 37
assistant   add 37 5                  tool   42
assistant   37 + 5 = 42.              done, 3 turns
```

## The problem

The simplest loop is a few lines: call the model, run any tools it asks for, and repeat until it stops asking. With a small local model, or a long task, that goes wrong in four ways:

- **It never ends:** A model that keeps asking for the same file keeps the loop running until someone stops the program.
- **It runs broken calls:** A reply cut off by the output limit may hold a tool call with only half its arguments. Running it could, for example, write half a file.
- **It mistakes silence for an answer:** A thinking model sometimes spends its whole reply on reasoning and returns nothing. A plain loop takes that empty reply as the final answer.
- **It loses the session on a crash:** If the code that runs the tools throws an exception, every turn made so far is lost with it.

`agent-loop` gives each of these its own stop reason, and still returns a conversation you can use.

## Flowchart

The whole loop at a glance. Each pass round the loop is one model call, and each exit on the right is a stop reason.

```flowchart
start: AGENT-LOOP(messages, llm, tools, run_tools)
loop:
if: Turn limit reached? | yes: end: Stop: max_turns
step: Run before_turn, then call the model
if: Cut off by the output limit? | yes: end: Stop: length, keep only the text
if: Empty again after a nudge? | yes: end: Stop: empty, nudge removed
if: Empty reply? | yes: step: Ask the model to continue | again
step: Add the reply to the conversation
if: No tool calls? | yes: end: Stop: done
if: Same calls a third turn running? | yes: end: Stop: stuck, calls answered
if: Same calls as last turn? | yes: step: Answer each call with a "not run" note | again
step: Run the tools
if: Runner failed? | yes: end: Stop: tool_error, calls answered
step: Add the tool results
again:
```

## Algorithm

The same path in words, for one pass of the loop. Steps 1 and 2 make the call, steps 3 to 5 decide what the reply means, and steps 6 and 7 deal with the tools it asks for.

1. **Budget:** Stop with `max_turns` once that many model calls have been made, because a turn limit works whatever the model does. Otherwise run `before_turn`, if given. {lines 2-3, 26}
2. **Call:** Call the model and count one turn. If the call itself fails, the error goes to the caller, who still has their messages. {line 4}
3. **Cut off:** If the reply hit the output limit, keep only its text and stop with `length`, because its tool calls may be incomplete. {lines 5-6}
4. **Empty:** If the reply is empty, ask the model once to continue. If the next reply is empty too, stop with `empty`. {lines 7-12}
5. **Answer:** Add the reply. If it asks for no tools, it is the final answer, so stop with `done`. {lines 13-14}
6. **Repeat:** If the reply makes exactly the same calls as last turn, answer each with a note instead of running it. A third turn running stops with `stuck`. {lines 15-21}
7. **Run:** Run the tools and add the results. If the runner fails, answer every call with the error and stop with `tool_error`. {lines 22-25}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
AGENT-LOOP(messages, llm, tools, run_tools, max_turns, before_turn)
 1  convo ← copy of messages; turns ← 0; repeats ← 0; last ← none; saved ← none
 2  while turns < max_turns do
 3      convo ← before_turn(convo)                    ▷ optional: compact, clear
 4      reply ← llm(convo, tools); turns ← turns + 1  ▷ model errors propagate
 5      if reply.finish_reason = "length" then         ▷ calls may be cut in half
 6          return convo + [assistant: reply.content], "length"
 7      if reply has no tool calls and no text then
 8          if saved ≠ none then return saved, "empty" ▷ second empty: drop nudge
 9          saved ← convo
10          convo ← convo + [user: NUDGE]      ▷ or added to a last user message
11          continue
12      saved ← none
13      convo ← convo + [reply.message]
14      if reply has no tool calls then return convo, "done"
15      sig ← (name, arguments) of each call, in order
16      if sig = last then repeats ← repeats + 1 else repeats ← 0
17      last ← sig
18      if repeats = 2 then return convo + NOTES(STUCK), "stuck"
19      if repeats = 1 then
20          convo ← convo + NOTES(REPEAT)              ▷ the call is not run
21          continue
22      results ← run_tools(reply.message)
23      if run_tools failed or length(results) ≠ number of calls then
24          return convo + NOTES(FAILED + error), "tool_error"
25      convo ← convo + results
26  return convo, "max_turns"
```

`NOTES(text)` gives one `tool` result per call, each saying `text`, so every call has a result whichever way the loop ends.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **What counts as a turn?** One model call, empty and repeated ones too, so the limit also bounds the cost of a model that keeps misbehaving. The default is 20.
- **What counts as stuck?** An exact repeat of the previous turn's calls, with the same names and the same argument text. The first repeat gets a note, not a stop, because small models often recover when told plainly. Gemini CLI and opencode also watch for repeats.
- **Why are the notes tool results?** Every call needs a result; many servers reject a call without one.
- **What happens to a cut-off reply?** Half an argument list is worse than none, so the loop keeps the text and stops. Others answer each cut call with an error and go on ([pi](https://github.com/badlogic/pi-mono/blob/main/packages/agent/src/agent-loop.ts)), or continue at most twice ([opencode](https://github.com/anomalyco/opencode/blob/dev/packages/core/src/session/runner/llm.ts)).
- **What if the tool runner fails?** A single tool's error, such as a missing file, should be an ordinary result. An exception from `run_tools` means the runner is broken, so the loop answers each call and stops rather than lose every turn so far.
- **Where does compaction go?** In `before_turn`, which runs before every model call, so it plugs in without changing the loop.
- **Only a turn limit?** Yes, here. For a time, token or cost budget, or a stop button, wrap the `llm` you pass in so it raises an error (Rust: returns `Err`) when the clock, the summed `usage` or a cancel flag says to stop. The error ends the loop, so keep the latest messages yourself, for example from `before_turn`. `08-autonomy/headless` enforces turn and time limits for unattended runs, and `01-loop/streaming-and-interrupt` stops a reply mid-stream.
- **Who limits the size of tool results?** The loop adds what `run_tools` returns as it is, so ==the runner must limit the size of its results==. `run_tool_calls` in `01-loop/tool-calling` does.

## Use it

Write your own `run_tools`, or use `run_tool_calls` from `01-loop/tool-calling`, then check `stop_reason` to see why the loop stopped.

```python
from llm import make_llm               # 00-start-here/client/llm.py
from agent_loop import agent_loop

llm = make_llm("http://localhost:8080/v1", "my-model")
def run_tools(message):                # or tool_calling from 01-loop/tool-calling
    return [{"role": "tool", "tool_call_id": c["id"], "content": my_run(c)} for c in message["tool_calls"]]

messages = [{"role": "user", "content": "Why does test_login fail?"}]
out = agent_loop(messages, llm, my_tools, run_tools, max_turns=30)
print(out["stop_reason"], out["messages"][-1]["content"])
```

## Code

The same function in three languages. Each file is complete on its own, so copy one, pass in your model and your tool runner, and call it.

{{code}}

## On local models

Small models on your own machine fail in ways large hosted ones rarely do. These are the failures this loop was written around.

- **Repeating a call:** Small models often read the same file again instead of using the result. A repeat gets a note, then a stop (pseudocode lines 18 to 21).
- **Empty replies:** A thinking model can spend its whole reply on reasoning and leave the content empty, so the loop asks once more (pseudocode line 10).
- **Low output limits:** Our client keeps `"length"` even when a cut call parsed, so the loop ==never runs cut-off calls== (pseudocode line 6).
- **Malformed arguments:** These go to `run_tools` unchanged, and the runner should answer with an error the model can act on.
- **Two user messages in a row:** Templates reject them, so the nudge extends a last user message.

## How it was tested

{{verified}}

## In real tools

Four tools with an agent loop of their own, and what each documents. Nothing here is copied from them.

- **Claude Code:** Its docs describe a loop of gathering context, taking action and verifying results. [How Claude Code works](https://code.claude.com/docs/en/how-claude-code-works)
- **Gemini CLI:** `loopDetectionService.ts` flags identical tool calls repeated 5 times (cycles up to 5 long) as a loop. [Source](https://github.com/google-gemini/gemini-cli/blob/main/packages/core/src/services/loopDetectionService.ts)
- **opencode:** `doom_loop` fires when the same tool call repeats 3 times with identical input; the default asks the user. [Permissions](https://github.com/anomalyco/opencode/blob/dev/services/site/src/docs/v1/content/permissions.mdx)
- **pi:** Tool calls from a reply cut off by the output limit are not run; each gets an error. [Source](https://github.com/badlogic/pi-mono/blob/main/packages/agent/src/agent-loop.ts)
