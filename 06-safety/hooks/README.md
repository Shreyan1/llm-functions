# hooks

`hooks` runs the user's shell commands before and after an agent's tool call, and turns their exit codes and output into continue or block.

Known as: hooks, PreToolUse and PostToolUse hooks (Claude Code, Codex CLI, Cline), BeforeTool and AfterTool hooks (Gemini CLI), tool hooks.

## What it does

A hook is a shell command the user attaches to a point in the agent's work. `PreToolUse` hooks run before a tool and can stop it, and `PostToolUse` hooks run after it and can replace its result. Each has an event, a matcher on the tool name and a command.

- **Input:** The hook reads the event as one JSON object on stdin, with the tool's name, its arguments and, after the tool, its result.
- **Answer:** ==Exit code 2 blocks, with stderr as the reason.== Exit 0 continues, and may print JSON that blocks or adds context. Any other failure is noted and ignored.
- **Limits:** At most 20 hooks, a timeout on each, and `max_bytes` read back per stream.

A hook that refuses force-pushes, and what `hooks` returns for it:

```sh
#!/bin/sh
if grep -q 'git push --force'; then
  echo "Force-pushing is not allowed here. Push to a new branch instead." >&2
  exit 2
fi
```

```
call     shell  {"command": "git push --force origin main"}
result   block, "Force-pushing is not allowed here. Push to a new branch instead."
```

## The problem

Some checks need more than rules on the call's text, such as formatting every edited file or logging every command. Users want to write those in any language without changing the agent, and running their commands brings its own failures.

- **A broken hook stops everything:** If any failure counts as "no", a hook that needs a missing `jq` blocks every tool call.
- **A hook that never ends:** One waiting for input, or one that starts a server, freezes the agent.
- **Output that floods the context:** A hook that prints a whole log can fill a small model's window.

## Flowchart

The whole function at a glance. Bad input is an error; a hook that fails is noted and skipped.

```flowchart
start: RUN_HOOKS(event, tool call, hooks)
step: Check the event, the limits and every hook
if: Anything malformed? | yes: end: Error
step: Write the event as JSON for the hooks' stdin
loop:
if: Another hook for this event and tool? | no: exit
step: Run it with a timeout, output capped
if: Exit 2, or JSON that says block? | yes: end: Block, with the reason
if: Timed out, failed or bad output? | yes: step: Add a note, skip it | again
step: Keep its additionalContext
again:
end: Continue, with context and notes
```

## Algorithm

The same path in words. Step 1 checks the input, steps 2 to 5 run the hooks, and step 6 gives the answer.

1. **Check:** Reject bad input and any malformed hook, even one for another tool, so a typo shows up at once. {lines 1-5}
2. **Build the event:** Arguments that form a JSON object go in exactly as the model wrote them, and anything else as a string, so the hook sees what the tool will see. {lines 6-8}
3. **Pick:** Take the hooks for this event whose matcher fits the tool name, in list order. {lines 10-11}
4. **Run:** Start the command with `/bin/sh` in its own process group. Stop the whole group at the timeout or when the hook ends, because a process left in the background would hold the output pipe open. {line 12}
5. **Judge:** Exit code 2 blocks with stderr as the reason, and exit 0 with a JSON object may block or add context. Anything else becomes a note, and the next hook runs. {lines 13-23}
6. **Return:** Once every hook has run, continue, with their context and notes. {line 24}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
RUN_HOOKS(event, tool, arguments, hooks, cwd, result, max_bytes)
 1  if event ∉ {PreToolUse, PostToolUse} then error
 2  if event = PostToolUse and result is not text then error
 3  if max_bytes < 1 or length(hooks) > 20 then error
 4  for each h in hooks do CHECK(h)         ▷ event, command, matcher, timeout
 5  if cwd is not a directory then error
 6  input ← arguments if they form a JSON object, else arguments as a string
 7  data ← {hook_event_name: event, tool_name: tool, tool_input: input}
 8  if event = PostToolUse then data.tool_response ← result
 9  contexts, notes ← [], []
10  for each h in hooks, in order do
11      if h.event ≠ event or not MATCHES(h.matcher, tool) then continue
12      code, out, err ← RUN(h.command, data, cwd, h.timeout, max_bytes)
13      if it timed out or could not start then add a note; continue
14      if code = 2 then return block, err or NO_REASON
15      if code ≠ 0 then add a note with err; continue
16      if out is longer than max_bytes then add a note; continue
17      if out is blank then continue
18      reply ← JSON(out)
19      if reply is not an object then add a note; continue
20      if reply.additionalContext is text then add it to contexts
21      if reply.decision ∈ {block, deny} then
22          return block, reply.reason or NO_REASON
23      if reply.decision is set then add a note
24  return continue, contexts joined by newlines, notes
```

The helpers:

- `MATCHES` is true for an empty matcher or `*`. Otherwise the matcher is names joined by `|`, and a name ending in `*` matches by prefix, as in `mcp__*`.
- `RUN` writes `data` to stdin, keeps the first `max_bytes` bytes of stdout and stderr, and reports a signal `n` as exit code `128 + n`, as the shell does.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Which exit code blocks?** Exit code 2, as Claude Code, Codex CLI and Gemini CLI document it. A crashing script returns 1, so if 1 blocked, a broken hook would block every call.
- **Why does a failing hook not block?** A formatter that times out should not stop all work, so ==a failure is noted and the call goes ahead==. Hooks are a guardrail, not a security boundary. A check that must hold belongs in `permission-rules` and a sandbox, or should end every error path in `exit 2`.
- **Can a hook approve a call?** No. Approving is the job of `permission-rules` and `approval-modes`, and an approving hook would be a way round a deny rule.
- **One at a time, or all at once?** One at a time in list order, where Claude Code and Codex CLI document parallel hooks. The notes come out the same every time, and a formatter listed after a blocking check never runs.
- **What does a hook read and print?** It reads `hook_event_name`, `tool_name`, `tool_input` and `tool_response`, names Claude Code, Codex CLI and Gemini CLI share, so existing scripts that read `.tool_input.command` work. It may print a top-level `decision`, `reason` and `additionalContext`, but not nested `hookSpecificOutput`, so exit code 2 is the portable way to block.
- **Why no regular expressions in the matcher?** The three languages' regular expressions differ, and tool names are plain words, so exact names, `|` and a trailing `*` are enough.

## Use it

Run the `PreToolUse` hooks before the tool and the `PostToolUse` hooks after it. Send the reason back as the tool result on a block, and write the notes to your log.

```python
from hooks import run_hooks

HOOKS = [{"event": "PreToolUse", "matcher": "shell", "command": "sh .agent/check.sh", "timeout": 10},
         {"event": "PostToolUse", "matcher": "edit_file", "command": "sh .agent/format.sh"}]

def call_tool(name, args, run_tool, cwd):          # name and arguments from one tool call
    before = run_hooks("PreToolUse", name, args, HOOKS, cwd)
    if before["decision"] == "block":
        return "Not run. " + before["reason"]
    result = run_tool(name, args)
    after = run_hooks("PostToolUse", name, args, HOOKS, cwd, result=result)
    text = after["reason"] if after["decision"] == "block" else result
    return "\n\n".join(t for t in (text, before["context"], after["context"]) if t)
```

## Code

The same function in three languages. Each file is complete on its own and needs `/bin/sh`, so macOS or Linux, not Windows.

{{code}}

## On local models

The model never calls `hooks`, but it reads every reason and every piece of context.

- **A bare refusal:** A small model told only "blocked" often sends the same call again. Write the reason as what to do instead, such as "Push to a new branch instead".
- **Where context goes:** Some chat templates reject a system message after the start, so add context to the tool result, as the example does.
- **Blank arguments:** Some local models send `""` for a tool without arguments. The hook gets `{}`.
- **A hook that talks too much:** Stderr is cut at `max_bytes` (10,000 by default) and longer stdout is ignored, so a noisy hook cannot fill a 16,000-token window.

## How it was tested

{{verified}}

The scripted cases run small real commands (`sh`, `echo`, `printf`, `cat`, `sleep`, `touch`, `kill`) instead of a model, so they need a POSIX system.

## In real tools

Four tools with hooks around tool calls, as their public docs describe them. Nothing here is copied from them.

- **Claude Code:** `PreToolUse` and `PostToolUse`, exit code 2 to block, other codes non-blocking. Hooks are documented as running in parallel with a 600-second default timeout, and JSON can also allow. [Hooks reference](https://code.claude.com/docs/en/hooks)
- **Codex CLI:** The same event names and exit code 2, a regular expression matcher, and hooks documented as launched concurrently and as a guardrail rather than full enforcement. [Hooks](https://learn.chatgpt.com/docs/hooks)
- **Gemini CLI:** `BeforeTool` and `AfterTool`, with a 60-second default timeout. Exit code 2 blocks with stderr, other codes are documented as warnings, and `block` as an alias for `deny`. [Hooks reference](https://geminicli.com/docs/hooks/reference/)
- **Cline:** Scripts named after the hook type in `.clinerules/hooks/`, answering with `cancel`, `errorMessage` and `contextModification`, on macOS and Linux only. [Cline v3.36 hooks](https://cline.bot/blog/cline-v3-36-hooks)
