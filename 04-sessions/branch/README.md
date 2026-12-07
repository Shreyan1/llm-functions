# branch

`branch` copies a session file up to a chosen message into a new file, leaving the original untouched, to try another direction from there.

Known as: `/branch` and `--fork-session` (Claude Code), `/fork` (Codex CLI, pi), session fork (OpenCode, Claude Agent SDK), conversation branching.

## What it does

A session file saved by `session-resume` holds one line of work. `branch` starts a second line from any point in it. It keeps the first `keep` messages of the source and writes them to a new file in the same JSON Lines format, with a note of where they came from. ==The source file is only read==, so the first attempt is still there to go back to.

It returns `{"messages": [...], "repairs": [...]}`, the branch's messages and one sentence for each repair made while reading the source. No model is called. For example:

```
session.jsonl    user, assistant, user "Now add a test", assistant      (unchanged)
branch(...)      keep = 2
try-b.jsonl      {"type":"compaction","messages":[user, assistant],
                  "branch":{"source":"session.jsonl","kept":2}}
```

## The problem

When the agent takes a wrong turn, or the user wants to compare two approaches, the choices without branching are poor.

- **Carry on and correct:** The wrong turn stays in the context, and a small model keeps drifting back to it.
- **Rewind in place:** Cutting the conversation back, as `checkpoints` does, throws the first attempt away.
- **Copy the file by hand:** A copy cut at the wrong line can end with a tool call and no result, which chat templates reject. A careless copy can also overwrite another session.

## Flowchart

The whole function at a glance. There are three error exits and one side step, which moves the cut.

```flowchart
start: BRANCH(source, target, keep)
if: Keep negative or no source file? | yes: end: Error
step: Replay the records, skipping bad lines and noting them
step: Pair tool calls with results, as session-resume loads
if: Keep more than the messages? | yes: end: Error
step: Cut after the first keep messages
if: Cut between a call and its results? | yes: step: Move the cut back before the call
if: Target already exists? | yes: end: Error, nothing written
step: Write one compaction record that names the source
end: Return the kept messages and the repairs
```

## Algorithm

The same path in words. Steps 1 to 3 read the source exactly as `session-resume` would, step 4 picks the cut, and steps 5 and 6 write and return the branch.

1. **Check:** A negative `keep` is an error, and so is a missing source file. {lines 1-2}
2. **Replay:** A message record adds its message, a compaction record replaces everything so far, and a broken or unknown line is skipped and noted. {lines 3-8}
3. **Pair:** Drop each tool result that no call asked for, and give each unanswered call a result saying it was interrupted. The message numbers are now the ones `load_session` would show. {lines 9-18}
4. **Cut:** A `keep` larger than the conversation is an error. While the message just after the cut is a tool result, move the cut back by one, so the branch never ends between a call and its results. {lines 19-22}
5. **Write:** Create the target only if nothing is there yet, then write one compaction record holding the kept messages and the source, in one write call. {lines 23-25}
6. **Return:** Give back the kept messages and the repairs, so the caller can carry on without loading the new file. {line 26}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
BRANCH(source, target, keep)
 1  if keep < 0 then error
 2  if no file at source then error
 3  messages ← [ ]; repairs ← [ ]
 4  for each non-blank line (n, text) of decode(bytes of source) do
 5      if text is not valid JSON then repairs ← repairs + "skipped line n"
 6      else if record.type = "message" then messages ← messages + [record.message]
 7      else if record.type = "compaction" then messages ← record.messages
 8      else repairs ← repairs + "skipped line n"          ▷ unknown record
 9  out ← [ ]; pending ← { }                           ▷ calls still waiting
10  for each m in messages + [end] do
11      if m.role = "tool" then
12          if m.tool_call_id in pending then remove it; out ← out + [m]
13          else repairs ← repairs + "dropped result"    ▷ no call asked for it
14          continue
15      for each call in pending do                    ▷ the program stopped
16          out ← out + [result INTERRUPTED]; repairs ← repairs + "added result"
17      if m ≠ end then out ← out + [m]
18      pending ← the tool_calls of m if m.role = "assistant", else { }
19  if keep > length(out) then error
20  c ← keep
21  while 0 < c < length(out) and out[c].role = "tool" do
22      c ← c − 1                          ▷ keep each call with its results
23  record ← {type: "compaction", messages: out[0..c), branch: {source, kept: c}}
24  create target, or error if a file is there        ▷ never overwrite
25  write JSON(record) + "\n" to target in one write call
26  return {messages: out[0..c), repairs: repairs}
```

Two details:

- Lines 3 to 18 repeat `load_session` from `session-resume` rule for rule, repair sentences included.
- Line 24 is one "create only if new" call, such as `open(target, "x")` in Python, so no other process can put a file there between a check and the write.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Copy the messages, or point at the source?** Copy them. A branch that only pointed at its source would break when the source was moved, deleted or compacted.
- **How is the point chosen?** By `keep`, a count of messages from the start of the list `load_session` returns. The format has no message ids, and these are the positions a user sees after resuming.
- **Move a bad cut back, or forward?** ==Back==, so the branch never holds more than was asked for. The call goes with its results, and the agent can make it again. `compact` moves its cut the same way.
- **What record holds the branch?** A compaction record with an extra `branch` field. `load_session` reads it without a repair note, whereas a record of a new type would be reported as unknown on every load.
- **What does the origin say?** The source path as given, and the number of messages kept. Pass an absolute path if the files may move.
- **Overwrite an existing file?** Never. Exclusive-create mode fails if anything is there, including the source itself.
- **Repair the copy, or copy it raw?** Repair it, so the branch opens cleanly on a strict chat template. The source keeps its damage and is never changed.
- **Branch the files on disk too?** No, only the conversation. Use `checkpoints` or a git worktree for the files.

## Use it

The user wants to retry their second prompt, message 2 in the list, another way. Branch before it, then save to the branch from then on.

```python
from branch import branch
from session_resume import append_message    # 04-sessions/session-resume

out = branch("session.jsonl", "try-b.jsonl", 2)
for sentence in out["repairs"]:
    print("branch:", sentence)
messages = out["messages"]
prompt = {"role": "user", "content": "Add the test with pytest instead"}
messages.append(prompt)
append_message("try-b.jsonl", prompt)        # the branch is a session file like any other
```

A `keep` at a user message ends the branch just before it, so the new prompt never follows another user message. The original stays available through `load_session("session.jsonl")`.

## Code

The same function in three languages. Each file stands alone and repeats the reading code of `session-resume`.

{{code}}

## On local models

`branch` calls no model, but what it writes is sent to one later. These are the failures it was written around.

- **The server died mid-tool:** The source can end with a call and no result. The branch gets a result saying the call was interrupted (pseudocode lines 15 and 16), so the model checks before assuming it worked.
- **A call cut off from its results:** Chat templates reject it. The cut moves back before the call (pseudocode lines 21 and 22).
- **Two user messages in a row:** Some templates reject them. Choosing `keep` at a user message avoids this.

## How it was tested

{{verified}}

## In real tools

Tools that offer the same thing, and how this function differs. Nothing here is copied from them.

- **Claude Code:** `/branch` and `--fork-session` are documented as copying the conversation so far into a new session with its own ID, leaving the original unchanged on disk. [Sessions](https://code.claude.com/docs/en/sessions)
- **Codex CLI:** `/fork` is documented as cloning the current chat with a fresh ID, leaving the original transcript untouched. `codex fork` does the same for a saved session. [Commands](https://learn.chatgpt.com/docs/developer-commands?surface=cli)
- **pi:** `/fork` is documented as creating a new session from an earlier user message, and the new file's header as holding `parentSession`, the original's path. [Sessions](https://docs.pi.dev/latest/sessions), [Session format](https://docs.pi.dev/latest/session-format)
- **OpenCode:** Its server API documents a fork that copies the history before a given message into a child session. [Server](https://opencode.ai/docs/server)
- **This function:** A count instead of an id, the origin kept in a compaction record rather than a header, and a cut that moves back rather than split a call from its results. These are our own design.
