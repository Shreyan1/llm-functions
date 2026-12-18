# session-resume

`session-resume` appends each message to a JSON Lines file as it happens and loads the conversation back later, repairing what a crash broke.

Known as: `/resume` (Claude Code), session persistence, session transcripts.

## What it does

An agent's conversation lives in memory, so when the program stops, it is gone. `session-resume` keeps a copy on disk as the session runs and gives it back on the next start. It is three functions, none of which calls a model:

- **`append_message`:** Writes one message to the end of the file. Call it for every message as soon as it exists.
- **`append_compaction`:** Writes the whole new conversation after it has been compacted.
- **`load_session`:** Reads the file back and returns `{"messages": [...], "repairs": [...]}`, with one sentence for each repair it made.

The file is ==append-only JSON Lines==: one record per line, never rewritten. For example:

```json
{"type":"message","message":{"role":"user","content":"Fix the bug in app.py"}}
{"type":"message","message":{"role":"assistant","content":"Found it."}}
{"type":"compaction","messages":[{"role":"user","content":"Summary of the talk."}]}
```

## The problem

If the program crashes, the conversation is lost and the user has to explain the task again. Saving every turn fixes that, but a crash can interrupt the save, or the agent's work. That leaves two kinds of damage:

- **A broken line:** The program stopped mid-write, so the last line is not valid JSON.
- **A tool call with no result:** The program stopped while a tool ran, so the call was saved but its result never was. Chat templates reject this.

Loading has to repair both and say what it repaired.

## Flowchart

The whole function at a glance. This is `load_session`; the two append functions are a few lines each and are shown in the pseudocode.

```flowchart
start: LOAD-SESSION(path)
if: File missing? | yes: end: Error
step: Decode the file and split it into lines
loop:
if: More lines? | no: exit
if: Line not valid JSON? | yes: step: Skip it and note its number | again
if: Compaction record? | yes: step: Replace all messages so far | again
if: Message record? | yes: step: Add the message | again
step: Skip it and note an unknown record
again:
step: Drop stray tool results; add "interrupted" results
end: Return messages and repairs
```

## Algorithm

The same path in words. Steps 1 to 3 read the file back into a list, steps 4 and 5 repair the list, and step 6 is how the file is written in the first place.

1. **Read:** A missing file is an error. Otherwise decode the file and split it into numbered lines, skipping blank ones. {lines 1-3}
2. **Replay:** A message record adds its message to the list. A compaction record replaces everything read so far, because it holds the full conversation as it stood after compacting. {lines 4-5, 8-9}
3. **Skip and note:** A line that is not valid JSON, or a record this version does not understand, is skipped wherever it is, and a sentence names its line number. {lines 6-7, 10}
4. **Pair:** Keep each tool result that answers a call still waiting for one. Drop any other tool result, because chat templates reject a result with no call. {lines 11-16}
5. **Interrupt:** A call still waiting at the next non-tool message, or at the end, gets a result saying the outcome is unknown. {lines 17-21}
6. **Append:** In APPEND-RECORD, each record is one line in one write call, with a newline first if the file does not end in one, so a torn last line costs only itself. {lines 1-3}

## Pseudocode

The exact version. The rest of the page refers to these line numbers. Step 6 refers to the first block; the other steps refer to LOAD-SESSION.

```pseudocode
APPEND-RECORD(path, record)
1  line ← JSON(record) + "\n"
2  if file is not empty and its last byte ≠ "\n" then line ← "\n" + line
3  write line to the end of the file with one write call
```

```pseudocode
APPEND-MESSAGE(path, m): APPEND-RECORD(path, {type: "message", message: m})
APPEND-COMPACTION(path, ms): APPEND-RECORD(path, {type: "compaction", messages: ms})
```

```pseudocode
LOAD-SESSION(path)
 1  if no file then error
 2  lines ← decode(bytes).split("\n")          ▷ a cut character harms one line only
 3  rows ← non-blank lines with their numbers
 4  messages ← [ ]; repairs ← [ ]
 5  for each (n, text) in rows do
 6      if text is not valid JSON then
 7          repairs ← repairs + "skipped line n"; continue   ▷ torn write or edit
 8      if record.type = "message" then messages ← messages + [record.message]
 9      else if record.type = "compaction" then messages ← record.messages
10      else repairs ← repairs + "skipped line n"        ▷ unknown record
11  out ← [ ]; pending ← { }                   ▷ calls still waiting for a result
12  for each m in messages + [end] do
13      if m.role = "tool" then
14          if m.tool_call_id in pending then remove it; out ← out + [m]
15          else repairs ← repairs + "dropped result"    ▷ no call asked for it
16          continue
17      for each call in pending do            ▷ unanswered: the program stopped
18          out ← out + [result INTERRUPTED]; repairs ← repairs + "added result"
19      if m = end then return {messages: out, repairs: repairs}
20      out ← out + [m]
21      pending ← the tool_calls of m if m.role = "assistant", else { }
```

Three details:

- In the code, a record must also have the right shape to count, since a message record needs an object `message`, and a compaction record a list `messages`. Anything else goes to line 10.
- A compaction record holds the full new list (line 9), so the last one in the file wins.
- Lines 17 and 18 run for every gap, not only at the end. `load_session` never changes the file.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Append, or rewrite each turn?** ==Append.== A crash mid-rewrite can destroy the old copy too, and rewrites cost more as the conversation grows. An append damages at most one line.
- **How is a compaction stored?** As a record with the full new list. It stands alone, and the file is never rewritten.
- **Fail or skip a bad line?** Skip and report it, wherever it is. Failing loses a session over one torn line.
- **What does an interrupted call get?** Outcome unknown, check first. Not "failed", because it may have run.
- **Which repairs?** Adding a result for an unanswered call and dropping a result with no call, the same two Codex CLI and pi make.
- **What after a checkpoint rewind?** Record the cut conversation with `append_compaction`; the latest compaction wins on load.
- **What about two processes?** One process writes a session file at a time. No locking here, so two writers can interleave or lose messages.

## Use it

On start, load the file if there is one and show the repairs. Then save every message as soon as it exists, before running any tools.

```python
import os
from session_resume import append_message, load_session

PATH = "session.jsonl"
messages = [{"role": "system", "content": "You are a coding assistant."}]
if os.path.exists(PATH):
    loaded = load_session(PATH)
    messages = loaded["messages"]
    for sentence in loaded["repairs"]:
        print("resume:", sentence)

def add(message):
    messages.append(message)
    append_message(PATH, message)       # save before doing anything else
```

After running `compact` or `auto-compact`, call `append_compaction` with the new list. The loaded list can end on a user message; the caller must avoid two user messages in a row. Files on disk and running processes are not restored.

## Code

The same three functions in each of three languages. All three write identical bytes, so a file saved by one can be loaded by another.

{{code}}

## On local models

Local servers are killed or run out of memory more often than hosted ones. These are the failures this function was written around.

- **The server dies mid-turn:** Each message is saved as it happens, so at most one message is lost.
- **Tool calls with no results:** Chat templates reject them. `load_session` adds the missing results (pseudocode lines 11 to 21).
- **A small model assumes success:** The added result text says the outcome is unknown and to check first.

## How it was tested

{{verified}}

## In real tools

Tools that solve the same problem, and what each does differently. Nothing here is copied from them.

- **Claude Code:** Documented as keeping JSONL transcripts under `~/.claude/projects/`, resuming from the last compaction summary plus later messages. Its docs warn that two terminals on one session can lose messages. [Sessions](https://code.claude.com/docs/en/sessions)
- **Codex CLI:** Its source inserts an `aborted` output after a call with none, and removes outputs without a call. [normalize.rs](https://github.com/openai/codex/blob/main/codex-rs/core/src/context_manager/normalize.rs)
- **pi:** Its source inserts a "No result provided" result for each orphaned call. [transform-messages.ts](https://github.com/badlogic/pi-mono/blob/main/packages/ai/src/api/transform-messages.ts)
- The record format and repairs above are our own design.
