# clear-tool-results

`clear-tool-results` frees context space by replacing old tool outputs in an agent conversation with short placeholder notes, without a model call.

Known as: `clear_tool_uses_20250919` (Anthropic context editing), `prune` (opencode), `ClearToolUsesEdit` (LangChain), tool result clearing.

## What it does

`clear-tool-results` finds old tool results and replaces the `content` of each with a one-line note saying which tool produced it, with which arguments, and how long it was. ==Nothing is removed, added or reordered==. Every message stays in place, and only the text of old `tool` messages changes.

It also returns how many results it cleared and the characters freed. The list you pass in is not changed. For example:

```
before   tool (read_file, 4,210 chars)
after    tool "[Old output of read_file (arguments {"path":"a.py"}) cleared ... 4,210 characters. ...]"
```

It sits beside `compact` as the cheaper step, because clearing first often frees enough that no summary is needed, and if the conversation is still too large afterwards, run `compact`.

## The problem

In a coding session, most tokens are old tool output, such as file contents, command output and search results the model has already acted on. There are two obvious ways to deal with them, and both have a cost:

- **Summarising is expensive:** `compact` frees the space, but costs a model call and loses detail.
- **Editing old messages a little at a time is slow:** A server reuses its work on the last prompt only up to the first change. Editing one old message makes it process everything after it again, so clearing a little each turn costs more than it saves.

What is needed is a way to free the space without a model call, done rarely and in large steps.

## Flowchart

The whole function at a glance. Each tool result passes through two checks before it is cleared, and the batch rule at the end can still undo the whole pass.

```flowchart
start: CLEAR-TOOL-RESULTS(messages, keep_recent, ...)
step: Protect the newest results and any unanswered batch
loop:
if: More messages? | no: exit
step: Remember each tool call by its id
if: Protected, short, cleared, or excluded? | yes: step: Skip it | again
step: Build the placeholder note
if: Note not shorter than the output? | yes: step: Skip it | again
step: Swap the note into the result
again:
if: Saving below min_batch_chars? | yes: end: Return the messages unchanged
end: Return the new list, cleared, chars_freed
```

## Algorithm

The same path in words. Step 1 decides what must stay, steps 2 to 4 clear what may go, and steps 5 and 6 decide whether to keep the result.

1. **Protect:** Protect the last `keep_recent` tool results. If the conversation ends on a batch of results the model has not answered yet, protect the whole batch, because the model is still using it. {lines 1-2}
2. **Scan once:** Walk through the messages once, recording each tool call by its id; a call always comes before its result. {lines 3-8}
3. **Skip:** Leave a result alone if it is protected, shorter than `min_chars`, already a placeholder, or from a tool in `exclude_tools`. A result whose call cannot be found is named `unknown`. {lines 9-13}
4. **Note:** Build the placeholder from the tool name and, when they are short, its arguments. If the note is not shorter than the output, skip it; otherwise swap it in. {lines 14-22}
5. **Batch rule:** If nothing was cleared, or the saving is below `min_batch_chars`, return the messages unchanged. One large edit later is cheaper than many small ones. {line 23}
6. **Return:** Otherwise return the new list, the count and the characters freed. {line 24}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
CLEAR-TOOL-RESULTS(messages, keep_recent, min_chars, min_batch_chars,
                   exclude_tools, max_args_chars)
 1  n ← number of messages with role "tool"
 2  b ← number of tool messages at the very end   ▷ batch not yet answered
 3  calls ← empty map; result ← []; freed ← 0; cleared ← 0; seen ← 0
 4  for each m in messages do
 5      for each call in m.tool_calls do calls[call.id] ← (name, arguments)
 6      append m to result
 7      if m.role ≠ "tool" then continue
 8      seen ← seen + 1
 9      if seen > n − max(keep_recent, b) then continue   ▷ newest stay
10      if length(m.content) < min_chars then continue
11      if m.content starts and ends like a placeholder then continue
12      (name, args) ← calls[m.tool_call_id], else ("unknown", "")
13      if name in exclude_tools then continue
14      where ← name
15      if args ≠ "" and length(args) ≤ max_args_chars then
16          where ← name + " (arguments " + args + ")"
17      note ← "[Old output of " + where + " cleared to save space: " +
18             COMMAS(length(m.content)) + " characters. Call the tool again ...]"
19      if length(note) ≥ length(m.content) then continue    ▷ no saving
20      result[last] ← m with content = note
21      freed ← freed + length(m.content) − length(note)
22      cleared ← cleared + 1
23  if cleared = 0 or freed < min_batch_chars then return messages unchanged
24  return result, cleared, freed
```

Line 11 recognises a finished note, so a second run changes nothing.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **When to clear?** ==In batches.== Nothing changes until the net saving reaches `min_batch_chars` (2,000); then everything eligible goes at once. `0` clears now.
- **How many recent results to keep?** The last `keep_recent` (3), and every result of a batch the model has not answered yet. Six parallel reads must not lose three.
- **Delete or replace?** Replace. Deleting breaks the pairing with `tool_calls`, which some templates reject. The note names the tool so the model can call it again.
- **When to call it?** Call it only when the conversation is large, for example when the token estimate passes a share of the window. Anthropic and LangChain default to a 100,000-token trigger; this function has no size option. `min_batch_chars` means the same as Anthropic's `clear_at_least`; LangChain's option of that name means the opposite (stop once this much is cleared).
- **What about short results?** Results under `min_chars` (200) stay; they are not worth a cache miss. Tools in `exclude_tools` never clear, such as a to-do list the model reads each turn.
- **What about long arguments?** Left out above `max_args_chars` (80), so a `write_file` call cannot make the note large again.

## Use it

Call it before a model request when the conversation is getting large, and carry on with the list it returns.

```python
from clear_tool_results import clear_tool_results

messages = [{"role": "system", "content": "You are a coding assistant."}]
# ... a long session appends to messages ...

out = clear_tool_results(messages, keep_recent=4, min_batch_chars=8000,
                         exclude_tools=["todo_list"])
messages = out["messages"]
print(out["cleared"], "cleared,", out["chars_freed"], "characters freed")
```

The model sees which tool and arguments produced each cleared output, so it can run the tool again. Put any tool whose output cannot be reproduced in `exclude_tools`.

## Code

The same function in three languages. Each file is complete on its own and needs no model.

{{code}}

## On local models

Local servers are slow to reprocess a prompt, and small models are less forgiving. These are the cases this function was written around.

- **Slow turns after every edit:** llama.cpp reuses its cache only for the unchanged start of the prompt. Batching keeps edits rare (pseudocode line 23).
- **A tool result without its call:** Some chat templates reject it. `clear-tool-results` removes no message, so every result keeps its call.
- **Broken JSON in `arguments`:** Copied into the note as written, never parsed.
- **A result whose call is missing:** It is named `unknown`, with no arguments (pseudocode line 12).
- **Re-reading the same file every turn:** Raise `keep_recent` or add that tool to `exclude_tools`.

## How it was tested

{{verified}}

## In real tools

Three tools that solve the same problem, and what each does differently. Nothing here is copied from them.

- **Anthropic context editing:** `clear_tool_uses_20250919` has `trigger` (default 100,000 input tokens), `keep` (default 3 tool uses), `clear_at_least`, `exclude_tools` and `clear_tool_inputs`. [Context editing](https://platform.claude.com/docs/en/build-with-claude/context-editing)
- **opencode v1.0.0:** `prune()` protects 40,000 tokens of recent tool output, prunes only when more than 20,000 tokens would be freed, and sends "[Old tool result content cleared]". [compaction.ts](https://github.com/anomalyco/opencode/blob/v1.0.0/packages/opencode/src/session/compaction.ts)
- **LangChain:** `ClearToolUsesEdit` defaults to trigger 100,000, keep 3, and the placeholder "[cleared]". [context_editing.py](https://github.com/langchain-ai/langchain/blob/62e8cc8f7eb9a966a2f9f534d56d647702691177/libs/langchain_v1/langchain/agents/middleware/context_editing.py)
