# shell

`shell` is a model-callable tool that runs a command with a timeout, stops every process it started, and returns its status and capped output.

Known as: Bash tool (Claude Code), `exec_command` (Codex CLI), `run_shell_command` (Gemini CLI), shell tool (opencode), run terminal command.

## What it does

A coding agent tests, builds and searches by running commands that the model asks for. `shell` is that tool in two parts. `shell_tool()` returns the ==tool definition the model reads==, and `shell` is the handler that runs each call.

The handler runs the command in a new shell, in a folder you choose, and replies with one short text. The first line says in words how the command ended. The output follows, with stdout and stderr in the order they were written. No model calls. For example:

```python
shell("pytest -q", cwd="/my/project")
->  Exit code 1.
    Output:
    F.
    FAILED test_app.py::test_port - assert 8080 == 9090
```

## The problem

Running a command is one line of code. Running commands that a model chose breaks in four ways:

- **It never ends:** Models start dev servers, watch modes and commands that wait for typed input, so the agent waits for ever.
- **Stopping the shell is not enough:** Its children keep running, and one that holds the output pipe keeps the agent waiting.
- **The output floods the context:** One verbose build can fill a small model's whole context window.
- **The ending is unclear:** A bare 127 or 143 means little to a small model, which then reports success.

## Flowchart

The whole handler at a glance. The first two side steps stop processes, and the last one shortens the output.

```flowchart
start: SHELL(command, cwd, timeout)
if: Blank command or bad argument? | yes: end: Error
step: Start the shell in a new process group, with no input
step: Collect stdout and stderr together, keeping head and tail
if: Still running at the timeout? | yes: step: Stop the whole group
if: Processes left behind in the group? | yes: step: Stop them and say so
step: Wait up to 1 second for the output to close
step: Describe the ending: exit code, signal or timeout
if: Output over max_bytes? | yes: step: Cut the middle, saying how much
end: Return the description and the output
```

## Algorithm

The same path in words. Steps 1 and 2 prepare and start the command, steps 3 and 4 make sure nothing outlives the call, and steps 5 and 6 write the reply.

1. **Check:** Refuse a blank command, a limit below 1 and a missing folder. Cut a timeout above 600 seconds to 600, because small models often send milliseconds. {lines 1-3}
2. **Start:** Run the command as the leader of a new process group, with empty input and stderr joined to stdout. A reader keeps the start and end of the output. {lines 4-5}
3. **Timeout:** Wait for the shell. If the timeout passes first, stop the whole group, which holds every process the command started. {lines 6-10}
4. **Clean up:** If it ended by itself, stop whatever it left running, such as `server &`, and say so. {lines 11-12}
5. **Drain:** Wait at most one second for the output pipe to close, because a process that left the group can hold it open for ever. {line 13}
6. **Reply:** Describe the ending in words, then give the output. If it was over `max_bytes`, a line in the middle says how many bytes are missing. {lines 14-21}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
SHELL(command, cwd, timeout, max_bytes, shell)
 1  if command is blank then error EMPTY
 2  if timeout < 1 or max_bytes < 1 or cwd is not a directory then error
 3  timeout ← min(timeout, 600)          ▷ a small model may send milliseconds
 4  p ← START(shell, command, cwd)       ▷ new process group, empty input
 5  in the background do READ(output of p, max_bytes)
 6  wait until p ends or timeout seconds pass
 7  timed_out, left ← false, false
 8  if p is still running then
 9      timed_out ← KILL_GROUP(p)        ▷ the shell and all it started
10      wait until p ends
11  else
12      left ← KILL_GROUP(p)             ▷ true if anything was still running
13  wait until READ reaches end of file, at most 1 second
14  status ← ENDING(timed_out, signal of p, exit code of p)
15  if left then status ← status + LEFT_RUNNING
16  text ← DECODE(head)                  ▷ bad bytes become U+FFFD
17  if total > |head| + |tail| then
18      text ← text + CUT(total − |head| − |tail|)
19  text ← text + DECODE(tail), with line breaks at the end removed
20  if text = "" then return status + NO_OUTPUT
21  return status + "Output:" + text

READ(pipe, max_bytes)
1  h ← ⌊max_bytes / 2⌋
2  for each chunk read from pipe, until end of file do
3      head ← head + the first h − |head| bytes of chunk
4      tail ← the last max_bytes − h bytes of (tail + the rest of chunk)
5      total ← total + |chunk|
```

Three helpers do the process work:

- `START` runs `/bin/sh -c 'exec "$0" -c "$1" 2>&1' shell command`. The small `/bin/sh` points stderr at stdout and then becomes bash (by default), so the command reaches bash untouched.
- `KILL_GROUP` sends SIGKILL to the group and returns whether anything received it.
- `ENDING` reports a timeout, then a signal, then the exit code, with a hint for 126, 127 and 129 to 192.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Merge stdout and stderr, or label them?** Merge them, in the order written. An error makes sense next to the line printed before it, and two separate pipes lose that order.
- **What happens at the timeout?** ==The whole process group gets SIGKILL==, at once. A SIGTERM first would let some tools tidy up, but it needs a second deadline, and a stuck command ignores it anyway.
- **What about `cmd &`?** It is stopped when the shell ends, and the reply says so. A server that outlived the call would hold ports the agent can no longer see.
- **Who chooses the working folder?** The caller, so a small model has one argument fewer to get wrong. The model can still write `cd sub && make`, and every call starts again in the same folder.
- **Why cap bytes, not characters?** The cap applies while reading, before decoding, so memory stays bounded however much a command prints. A cut can split a character, which shows as U+FFFD.
- **What is allowed to run?** Not decided here. Run `check_permission` from 06-safety/permission-rules first.
- **Is the command isolated?** No. ==It runs with the agent's own rights==, so it can read and change anything the agent can. Wrap it with `06-safety/sandbox` to limit writes and the network, or run the agent in a container.

## Use it

Send the definition with each request, check each call against your rules, run it, and send back the text, error or not.

```python
import json
from shell import shell, shell_tool, ShellError

reply = llm(messages, [shell_tool()])
messages.append(reply["message"])
for call in reply["message"].get("tool_calls", []):
    try:
        args = json.loads(call["function"]["arguments"])   # check permission rules here
        result = shell(args["command"], "/my/project", timeout=args.get("timeout", 120))
    except (ShellError, ValueError, KeyError, TypeError) as e:
        result = str(e)   # the error text is written for the model
    messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})
```

## Code

The same handler in three languages. Each file is complete on its own and runs on Linux and macOS; Python needs 3.11 or newer.

{{code}}

## On local models

Small models choose commands less carefully than large hosted ones. This tool was written around these failures.

- **Commands that wait for input:** Input is empty (pseudocode line 4), so `read`, a bare `cat` or a password prompt ends at once instead of hanging until the timeout.
- **Servers and watch modes:** The description says not to start them. When the model does, the timeout reply says why it failed, so it does not retry with a longer wait.
- **A timeout in milliseconds:** A small model may ask for 30000. It is cut to 600 seconds, not refused (pseudocode line 3).
- **Misreading the ending:** The status comes first, in words, such as "usually means the command was not found" for 127.
- **Huge output:** The default cap is 10,000 bytes, about a sixth of a 16,000-token window. The cut line suggests saving the output to a file and searching it.

## How it was tested

{{verified}}

## In real tools

Five tools that solve the same problem, and what each does differently. Nothing here is copied from them.

- **Claude Code:** Documented as a two-minute default timeout that the model can raise to ten minutes, and about 30,000 characters of output inline. [Tools reference](https://code.claude.com/docs/en/tools-reference#timeout-and-output-limits)
- **Codex CLI:** Its source documents a 10-second default, stopping the process group, and waiting at most 2 seconds for pipes that grandchildren hold open. [exec.rs](https://github.com/openai/codex/blob/d9fd54530c3302f6aa466d8d0d8191b23b0fee61/codex-rs/core/src/exec.rs)
- **Gemini CLI:** Documented as running `bash -c` and returning stdout and stderr separately, with the exit code and background process ids. [Shell tool](https://geminicli.com/docs/tools/shell/)
- **opencode:** Documented as a two-minute default timeout in milliseconds, a `workdir` argument, and long output shortened with the full copy kept in a file. [Tools](https://opencode.ai/docs/tools/)
- **Cline:** Documented as asking the model to mark each command as needing approval or not, with no fixed allowlist. [Auto approve](https://docs.cline.bot/features/auto-approve)
