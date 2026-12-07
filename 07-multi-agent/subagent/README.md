# subagent

`subagent` hands a self-contained task from the main model to a fresh conversation with its own tools, and returns only that conversation's final answer.

Known as: subagent (Claude Code, Codex, Gemini CLI, opencode), Agent tool and formerly Task tool (Claude Code), delegation.

## What it does

A *subagent* is a second model conversation that does one job for the first. The main model calls the `subagent` tool with a task in plain words. `subagent` starts a conversation holding only a short system prompt and that task, lets the model work with a tool list the caller chose, and sends back ==only the final answer== as the tool result. The searching and the file contents never reach the main conversation.

`subagent_tool(tools)` returns the tool definition the main model sees, and `subagent(arguments, llm, tools, run_tools)` runs one call of it. For example:

```
main model   subagent {"task": "Find where the port is set; report file and line."}
subagent     system, task -> read_file config.py -> read_file main.py -> answer
tool result  "main.py line 12 sets PORT = 8443."
```

## The problem

Some jobs need many tool calls but only a short answer, such as finding where a setting lives. Done in the main conversation, or by a careless helper, they go wrong:

- **The context window fills up:** Every file read stays in the main conversation and is sent again with each request. On a 16,000-token local model, a few reads leave little room for the real task.
- **A naive helper never stops:** A second loop without limits can run until its own window is full, return a 20,000-character answer, or start a helper of its own, which starts another.

## Flowchart

The whole function at a glance. The loop is that of `01-loop/agent-loop`, with the last turn kept back for an answer.

```flowchart
start: SUBAGENT(arguments, llm, tools, run_tools)
if: No task in the arguments? | yes: end: Return how to call the tool
step: Start a fresh conversation with the system prompt and task
step: Remove the subagent tool from the helper's tools
loop:
if: More than one turn left? | no: exit
step: Call the model with the helper's tools
if: Cut off, empty twice or stuck? | yes: end: Return the text so far, or why none
if: No tool calls? | yes: end: Return the answer, clipped
step: Run the calls it may make, answer the rest with a note
if: Runner failed? | yes: end: Return why there is no answer
again:
step: On the last turn, add a wrap-up note and call with no tools
end: Return the answer marked partial, or why there is none
```

## Algorithm

The same path in words. Steps 1 and 2 set up the subagent, steps 3 to 5 are its loop, and steps 6 and 7 make sure the main model always gets a clear reply.

1. **Read the task:** Take the `task` string from the call's arguments. If it is missing or blank, tell the main model how to call the tool, because the mistake is its to fix. {lines 1-4}
2. **Start fresh:** Build a conversation of the system prompt and the task alone, and drop any tool named `subagent` so the helper cannot start another. {lines 5-6}
3. **Call:** Call the model with the helper's tools. A reply cut off at the output limit, or two empty replies in a row, ends the run. A reply without tool calls is the answer. {lines 7-14}
4. **Repeat:** If the reply makes exactly the same calls as the turn before, answer each with a note instead of running it. A third turn running stops the subagent as stuck. {lines 15-17}
5. **Run:** Pass `run_tools` only the calls to tools this subagent was given. Any other call gets a "not run" note that says why. If the runner fails, stop. {lines 18-21}
6. **Last turn:** With one turn left, add a note saying the turns are up and call the model with no tools, so it must answer in text. {lines 22-26}
7. **Reply:** Clip the answer to `max_answer_chars` and mark it if it is partial or cut off. With no answer, say why in one sentence. {lines 27-30}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
SUBAGENT(arguments, llm, tools, run_tools, system, max_turns, max_answer_chars)
 1  if max_turns < 1 or max_answer_chars < 1 then error
 2  task ← trimmed "task" string in arguments     ▷ or "prompt", "message", ...
 3  if arguments are not a JSON object or task is blank then
 4      return BAD_ARGUMENTS, "bad_arguments"            ▷ no model call
 5  tools ← tools without the one named "subagent"       ▷ no nesting
 6  convo ← [system: system, user: task]; turns ← 0      ▷ no parent history
 7  while turns < max_turns − 1 do
 8      reply ← llm(convo, tools); turns ← turns + 1
 9      if finish_reason = "length" then return FINISH(reply.content, "length")
10      if reply has no tool calls and no text then
11          if the previous reply was empty too then return FINISH("", "empty")
12          convo ← convo + [user: NUDGE]; continue   ▷ or added to a user message
13      convo ← convo + [reply.message]
14      if reply has no tool calls then return FINISH(reply.content, "done")
15      if the calls equal last turn's calls then
16          if they did last turn too then return FINISH("", "stuck") after NOTES
17          convo ← convo + NOTES(REPEAT); continue     ▷ the calls are not run
18      results ← run_tools(reply with only the calls to names in tools)
19      if run_tools failed or length(results) is wrong then
20          return FINISH("", "tool_error") after NOTES(FAILED + error)
21      convo ← convo + results, with a NOT-RUN note for each other call, in order
22  if turns > 0 then convo ← convo + [user: WRAP_UP]
23  reply ← llm(convo, no tools); turns ← turns + 1    ▷ any calls are not run
24  if finish_reason = "length" then return FINISH(reply.content, "length")
25  if turns = 1 and reply has text then return FINISH(reply.content, "done")
26  return FINISH(reply.content, "max_turns")
FINISH(answer, stop_reason)
27  if answer is blank then return NO_ANSWER + WHY[stop_reason]
28  if length(answer) > max_answer_chars then
29      answer ← first max_answer_chars characters + how many were cut
30  return MARK[stop_reason] + answer        ▷ "ran out of turns", "cut off" or none
```

The result holds `text` (the tool result for the main model), `stop_reason`, `turns` and `messages`, the subagent's own conversation for logs. `NOTES(text)` gives one `tool` result per call, as in `agent-loop`.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **What does the subagent see?** The system prompt and the task, nothing else (pseudocode line 6). The parent's history would fill the subagent's window, so the tool description asks for a task that stands alone.
- **Why can a subagent not start another?** Each level multiplies cost, and a small model allowed to delegate often hands the same task straight on. The tool is removed (pseudocode line 5), and ==a call to it anyway gets a note saying why==.
- **Why check calls against the tool list?** Callers usually share one `run_tools`. A read-only subagent that invents a `write_file` call would otherwise write the file, so the list is enforced in the loop, not only shown to the model.
- **What happens at the turn limit?** The last turn is kept for an answer, sent with no tools and a wrap-up note, because half an answer, marked as such, is more use than none.
- **How big can the answer be?** The system prompt asks for under 300 words and the code clips at `max_answer_chars`, 4,000 by default, because the answer lands in the window this function protects.
- **Why return text for failures instead of raising?** The main model reads the tool result and can try another way. Only caller mistakes raise; model errors propagate as in `agent-loop`.
- **What is left out?** Parallel and background subagents, named agent types and resuming a subagent. Each needs state across calls; this is one call in, one answer out.

## Use it

Give the main model `subagent_tool`, and run its calls with `subagent`. One `run_tools` can serve both, because the subagent only runs the tools it was given.

```python
from llm import make_llm                  # 00-start-here/client/llm.py
from agent_loop import agent_loop         # 01-loop/agent-loop
from subagent import subagent, subagent_tool

llm = make_llm("http://localhost:8080/v1", "my-model")
helper_tools = [read_file_tool, grep_tool]          # read-only tools for the helper
def run_tools(message):
    return [run_subagent(c) if c["function"]["name"] == "subagent" else my_run(c) for c in message["tool_calls"]]
def run_subagent(call):
    out = subagent(call["function"]["arguments"], llm, helper_tools, run_tools, max_turns=8)
    return {"role": "tool", "tool_call_id": call["id"], "content": out["text"]}
out = agent_loop(messages, llm, main_tools + [subagent_tool(helper_tools)], run_tools)
```

## Code

The same function in three languages. Each file is complete on its own, so copy one, pass in your model, the helper's tools and your tool runner, and call it.

{{code}}

## On local models

Small models on your own machine fail in ways large hosted ones rarely do. These are the failures this function was written around.

- **The task under another name:** Models trained on other agents send `prompt`, `message` or `description`. Those are accepted (pseudocode line 2).
- **Calls to tools that are not there:** Each gets a note listing the tools it can use (pseudocode line 21).
- **Tool calls on the last turn:** Some models write a call even with no tools offered. It is never run, and any text beside it is kept (pseudocode line 23).
- **Empty, repeated and cut-off replies:** Handled as in `agent-loop` (pseudocode lines 9 to 17).
- **A small window:** Ten turns of file reads can overflow 16,000 tokens, so keep `max_turns` low and let `run_tools` limit each result, as `01-loop/tool-calling` does.

## How it was tested

{{verified}}

## In real tools

Four agents with subagents, and what their public docs say. Nothing here is copied from them.

- **Claude Code:** Documented as starting each subagent in a fresh context window without the conversation history. `maxTurns` returns output marked as partial, and nesting is allowed three layers deep by default. [Subagents](https://code.claude.com/docs/en/sub-agents)
- **Gemini CLI:** Documented as giving each subagent an isolated context, with `max_turns` defaulting to 30. Subagents cannot call other subagents. [Subagents](https://github.com/google-gemini/gemini-cli/blob/main/docs/core/subagents.md)
- **opencode:** Documented as running subagents with fresh context in child sessions. At the `steps` limit it removes the tools for the final step and asks for a text summary, as this function does. [Agents](https://opencode.ai/docs/agents/)
- **Codex:** Documented as having subagents inherit the parent's sandbox and approval settings, with the advice that they return summaries, not raw output. [Subagents](https://learn.chatgpt.com/docs/agent-configuration/subagents)
