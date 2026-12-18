# headless

`headless` runs one agent task with no person present, refusing calls that need approval, enforcing turn and time limits, and reporting one JSON result.

Known as: `claude -p` (Claude Code), `codex exec` (Codex CLI), headless mode (Gemini CLI), `opencode run` (opencode), `goose run` (Goose), non-interactive mode, print mode.

## What it does

An agent in a script or a CI job has nobody to answer its questions. `headless` wraps an agent you already have, such as `agent-loop`. ==Every call that would ask a person is refused==, with a reply telling the model that no one is there and to try another way. The run stops at a turn or time limit and ends with one report, whose `exit_code` the script passes to the shell.

The report always has the same fields, whatever happened:

```json
{"status": "blocked", "exit_code": 5, "final": "", "turns": 3, "seconds": 41,
 "refused": [{"name": "write_file", "arguments": "{\"path\":\"a.txt\"...}", "decision": "ask"}, ...],
 "error": "too many tool calls in a row were refused"}
```

```
done 0    error 1    max_turns 3    timeout 4    blocked 5    incomplete 6
```

An optional `on_event` callback receives one event per model turn, one per tool call and a final `result` event, ready to write as JSON lines.

## The problem

An agent built for a person at a keyboard misbehaves when nobody is there. Three things go wrong:

- **It waits forever:** A permission prompt in a CI job hangs until the job's own timeout kills it.
- **It never stops:** A small model that keeps reading files burns turns and money with no upper bound.
- **The script cannot tell what happened:** Prose and an exit code of 0 or 1 cannot say whether the agent finished, hit a limit or was blocked.

## Flowchart

The whole function at a glance. The loop is the agent's own loop, seen through the model and tool runner that `headless` hands it.

```flowchart
start: HEADLESS(messages, run_agent, llm, run_tools, permission)
step: Wrap the model and the tool runner the agent will use
step: Run the agent with the wrapped model and tools
loop:
if: Turn or time limit reached? | yes: end: Stop: max_turns or timeout
if: Too many refusals in a row? | yes: end: Stop: blocked
step: Call the model and send a turn event
if: Any tool calls? | no: exit
step: Run allowed calls; answer "ask" and "deny" with a refusal
again:
if: Model or agent error? | yes: end: Status error
end: Status done or incomplete, with its exit code
```

## Algorithm

The same path in words. Steps 2 and 3 build the two wrappers, and steps 4 to 6 run the agent and report.

1. **Check:** Reject an empty conversation or a limit that is not positive, because either gives a report that looks right and is not. {line 1}
2. **Guard the model:** Before each model call, stop if a limit is reached or the run is blocked. After it, count the turn, keep any text as the final answer and send a turn event. {lines 3-9}
3. **Guard the tools:** Ask `permission` about each call. Allowed calls go to your tool runner, and the others get a refusal reply so every call is still answered. Too many refusals in a row block the run. {lines 10-18}
4. **Run:** Call `run_agent` with the two wrappers. Any error, including the stop signal from step 2, is caught here. {line 19}
5. **Status:** A limit decides first, then an error, then the agent's `stop_reason`, where only `done` counts as finished. {lines 20-25}
6. **Report:** Build the report with its exit code, send it as the last event and return it. {lines 26-27}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
HEADLESS(messages, run_agent, llm, run_tools, permission, clock, limits)
 1  if messages is empty or a limit is not positive then error
 2  start ← clock(); turns ← 0; stop ← none; final ← ""; refused ← []; row ← 0
 3  procedure GUARDED-LLM(convo, tools)
 4      if stop = none and turns ≥ max_turns then stop ← "max_turns"
 5      if stop = none and clock() − start ≥ max_seconds then stop ← "timeout"
 6      if stop ≠ none then error "stopped"           ▷ the agent passes it up
 7      reply ← llm(convo, tools); turns ← turns + 1
 8      if reply.content is not blank then final ← reply.content
 9      EMIT(turn event); return reply
10  procedure GUARDED-TOOLS(message)
11      for each call in message.tool_calls do
12          d ← permission(call.name, call.arguments)  ▷ anything else is "deny"
13          EMIT(tool event)
14          if d = "allow" then keep call to run; row ← 0
15          else answer call with REFUSAL[d]; add it to refused; row ← row + 1
16      if row ≥ max_refusals then stop ← "blocked"   ▷ ends at the next model call
17      results ← run_tools(message with only the kept calls)
18      return refusals and results, in the order of the calls
19  out, err ← run_agent(messages, GUARDED-LLM, GUARDED-TOOLS)   ▷ errors caught
20  if stop ≠ none then status ← stop
21  else if err ≠ none then status ← "error"
22  else if out has no stop_reason then error
23  else if out.error ≠ none then status ← "error"
24  else if out.stop_reason = "done" then status ← "done"
25  else status ← "incomplete"
26  report ← {status, EXIT[status], final, turns, seconds, refused, error text}
27  EMIT(result event); return report
```

`REFUSAL["ask"]` says the call needs a person's approval, no one is present, and to try another way. `REFUSAL["deny"]` says the call is not allowed in this run. Only line 22 raises, because a `run_agent` with no `stop_reason` is a bug in the caller's code.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Wrap the agent, or write a new loop?** Wrap it. Any loop that takes a model and a tool runner works unchanged, and the limits hold even if the loop has none of its own.
- **What does "ask" become?** A refusal the model can read, never a wait. It says plainly that nobody can approve the call, because a model told only "denied" tends to ask again.
- **When is a run blocked?** After three refused calls in a row by default (`max_refusals`). An allowed call resets the count, so a model that finds another way keeps working.
- **Where are the limits checked?** Before each model call, because a running call cannot be interrupted from the same thread. Give the client and each tool their own timeouts. ==Stopping between steps leaves the conversation valid==.
- **Which exit codes?** Only `done` gives 0. An agent that stopped early gives 6, because it did not finish. Code 2 is skipped, since shells and argument parsers use it for bad usage.
- **What goes in the report?** The status, the last text, the counts and the refused calls, but not the conversation, which can be large. The events give a full log.
- **Why pass the clock in?** So the time limit can be tested exactly, and so you can pick a monotonic clock that does not jump with the system time.

## Use it

Wire it to `agent-loop` and `permission-rules`, then hand the exit code to the shell. Events go to stderr as JSON lines, the report to stdout.

```python
import json, sys, time
from llm import make_llm                          # 00-start-here/client/llm.py
from agent_loop import agent_loop                 # 01-loop/agent-loop
from permission_rules import check_permission     # 06-safety/permission-rules
from headless import headless

llm = make_llm("http://localhost:8080/v1", "my-model")
rules = {"allow": ["read_file", "shell(pytest*)"], "ask": [], "deny": []}
permission = lambda name, args: check_permission(name, args, rules, root=".")["decision"]
run_agent = lambda m, model, run: agent_loop(m, model, my_tools, run, max_turns=1000)
log = lambda event: print(json.dumps(event), file=sys.stderr)
out = headless([{"role": "user", "content": sys.argv[1]}], run_agent, llm, my_run_tools, permission,
               time.monotonic, max_turns=30, max_seconds=900, on_event=log)
print(json.dumps(out)); sys.exit(out["exit_code"])
```

## Code

The same function in three languages. Each file is complete on its own, so copy one and pass in your agent, model, tool runner, permission check and clock.

{{code}}

## On local models

Small models on your own machine fail in ways large hosted ones rarely do. These are the failures this function was written around.

- **Asking again after a refusal:** An identical repeat is stopped by `agent-loop` as stuck and reported as `incomplete`. Varied retries end as `blocked` (pseudocode line 16).
- **Malformed arguments:** The permission check sees the raw text, and the refused list keeps it, cut to 200 characters, so the log shows what the model tried.
- **Slow thinking models:** One long reply can outlast the time limit, which is checked between calls (pseudocode line 5). Set the client's own timeout too.
- **Empty or cut-off replies:** These end the agent loop early, so the status is `incomplete` with exit code 6, not `done`. `final` keeps the last text written.

## How it was tested

{{verified}}

## In real tools

Five tools with an unattended mode, as their public docs describe it. Nothing here is copied from them, and exit codes differ between tools.

- **Claude Code:** `claude -p` is documented as exiting 0 on success and non-zero on failure, with `--output-format json` or `stream-json`. `--max-turns` limits turns, and `--permission-prompts none` denies anything that would prompt, telling Claude nobody can approve it. The result lists `permission_denials`. [Run Claude Code programmatically](https://code.claude.com/docs/en/headless), [CLI reference](https://code.claude.com/docs/en/cli-reference), [TypeScript SDK](https://code.claude.com/docs/en/agent-sdk/typescript)
- **Codex CLI:** `codex exec --json` is documented as writing JSON lines, with events such as `turn.started`, `turn.failed` and `item.*`, in a read-only sandbox by default. The page gives no numeric exit codes. [Non-interactive mode](https://developers.openai.com/codex/noninteractive)
- **Gemini CLI:** Headless mode is documented with a JSON object of `response`, `stats` and `error`, a stream of events ending in `result`, and exit codes 0, 1, 42 for bad input and 53 for the turn limit. [Headless mode reference](https://geminicli.com/docs/cli/headless/)
- **opencode:** `opencode run` is documented for scripts and CI, with `--format json` for raw JSON events and `--auto` to approve permissions not explicitly denied. [CLI](https://opencode.ai/docs/en/cli)
- **Goose:** `goose run --output-format json` is documented for CI. The headless guide says it cannot prompt for permission there, so it uses configured defaults or fails safely, and suggests `GOOSE_MAX_TURNS`. [Running tasks](https://goose-docs.ai/docs/guides/running-tasks), [Headless Goose](https://goose-docs.ai/docs/tutorials/headless-goose)
