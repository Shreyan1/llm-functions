# auto-memory

`auto-memory` gives the model a memory tool for short notes kept in a file you name, so the next session starts knowing them.

Known as: auto memory (Claude Code), Memories (Codex CLI), `save_memory` (Gemini CLI), Memory Bank (Cline), memory tool (Claude API), long-term memory, persistent memory.

## What it does

A model forgets everything when a session ends. `auto-memory` lets it write down the few facts worth keeping and shows them to it next time. It has three parts:

- `auto_memory_tool()` returns the definition of a tool called `memory`, whose `action` is `add`, `update` or `remove`.
- `auto_memory(path, arguments)` runs one call, rewrites the file and returns the notes plus a reply for the model.
- `memory_prompt(path)` returns the notes as text for the next session's system prompt.

The file is plain Markdown, one note per line, so a person can read and edit it:

```markdown
# Memory

- The user prefers British spelling in docs
- Run the tests with make test
```

## The problem

A model that writes to a file it reads again later needs limits. Without checks, four things go wrong:

- **It keeps secrets:** A user pastes an API key and the model saves it, so the key sits in a plain file and in every later prompt.
- **It repeats itself:** The same fact is saved each session in slightly different words.
- **It grows without end:** Every note costs tokens in every later request.
- **It saves filler:** Notes such as "ok" or "done" help nobody.

So every call is checked, and ==a refused note never reaches the file==.

## Flowchart

The whole handler at a glance. Every exit on the right is an error written for the model.

```flowchart
start: AUTO-MEMORY(path, arguments, max_notes, max_chars)
if: Not an object with a known action? | yes: end: Error naming the fix
step: Read the saved notes from the file
if: A line in the file is not a note? | yes: end: Error
if: Note too short, too long or a secret? | yes: end: Error
if: Old quotes no note, or several? | yes: end: Error
if: Same words as another note? | yes: end: Error naming that note
if: Adding, and memory is full? | yes: end: Error
step: Add, replace or remove the note
step: Write a temporary file and rename it over the old one
end: Return the notes and what changed
```

## Algorithm

The same path in words. Steps 1 to 3 check the request, steps 4 and 5 compare it with the saved notes, and step 6 writes.

1. **Parse:** The arguments must be a JSON object whose `action` is `add`, `update` or `remove`, in any case. Otherwise the error shows the right shape. {lines 1-5}
2. **Read:** The file's `- ` lines are the notes, and a missing file has none. Any other line that is not a heading or blank is an error, since the file belongs to something else. {line 6}
3. **Check the note:** The note is put on one line and a list bullet is dropped. It needs 8 to `max_chars` characters, at least one letter and nothing that looks like a secret. {line 7}
4. **Find the target:** For `update` and `remove`, `old` quotes the saved note. A note with exactly those words wins, otherwise the one note that contains them. None or several is an error. {lines 8-14}
5. **Refuse repeats and overflow:** A note with the same words as another, ignoring case and punctuation, is refused, and so is a new note when memory is full. {lines 15-16}
6. **Write:** The list goes to a temporary file renamed over the old one, so a crash never leaves half a file. {lines 17-19}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
AUTO-MEMORY(path, arguments, max_notes, max_chars)
 1  if max_notes < 1 or max_chars < 8 then error
 2  args ← arguments parsed as JSON, or error NOT_JSON
 3  if args is not an object then error NOT_OBJECT
 4  action ← args.action trimmed and in lower case, or error NO_ACTION
 5  if action is not "add", "update" or "remove" then error BAD_ACTION
 6  notes ← READ-NOTES(path);  keys ← [KEY(n) for each n in notes]
 7  if action ≠ "remove" then note ← CHECK(args, max_chars)
 8  if action ≠ "add" then
 9      old ← args.old, or args.note when action = "remove" and old is missing
10      if old is not text or KEY(old) = "" then error NO_OLD
11      found ← every i with keys[i] = KEY(old)
12      if found is empty then found ← every i where keys[i] has KEY(old) as words
13      if found is empty then error NO_MATCH;  if length(found) > 1 then error
14      target ← found[0]
15  if KEY(note) = keys[i] for some i ≠ target then error DUPLICATE(notes[i])
16  if action = "add" and length(notes) ≥ max_notes then error FULL
17  changed ← notes with note added, or notes[target] replaced or removed
18  write HEADER and a "- " line per note of changed to path.tmp, rename it to path
19  return changed, what changed + "Memory holds n of max_notes notes."
```

```pseudocode
CHECK(args, max_chars)
1  if args.note is not text then error RENAMED(other name found) or NO_NOTE
2  note ← the words of args.note joined by single spaces, minus a leading bullet
3  if length(note) < 8 or note has no letter then error SHORT
4  if length(note) > max_chars then error LONG
5  if LOOKS-SECRET(note) then error SECRET
6  return note
```

```pseudocode
LOOKS-SECRET(note)
1  if note contains "-----BEGIN" then return true          ▷ a private key block
2  for each run w of ASCII letters, digits, "-" and "_" in note do
3      if length(w) ≥ 20 and w starts with a known key prefix
4          and w contains a digit then return true        ▷ such as sk-... or ghp_
5  for each word in note that contains "://" do
6      if its host part has the form user:password@host then return true
7  for each place a secret word starts in note, in lower case, do
8      if ":" or "=" follows, then a letter or digit, then return true
9  return false
```

`KEY` keeps only lower-case letters and digits, so `Use pnpm, not npm.` and `use pnpm not npm` are the same note. `memory_prompt` reads the same file and returns a short header and the notes, or nothing when there are none.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **A file the caller names, or a folder the model writes to?** One file, named by the caller. The model never sends a path, so it cannot reach other files.
- **One line per note, or free Markdown?** One line of at most 200 characters by default, cheap to load every session and easy to compare.
- **How does the model pick a note to change?** By quoting words from it in `old`. Numbers shift after a removal and small models copy ids badly.
- **What counts as a repeat?** The same words, ignoring case and punctuation. Catching a paraphrase would need a model call.
- **How are secrets caught?** By four simple patterns, namely a private key block, a known key prefix such as `sk-` or `ghp_`, a password in a URL, and a word such as `password` followed by `:` or `=` and a value. ==They catch accidents, not a determined model.== The error never repeats the secret.
- **What does it not track?** Where a note came from, when it expires, or which project it belongs to beyond the file you name. There is no lock either, so two agents writing one file at once can lose a change. Use one file per running agent.
- **What happens when memory is full?** The note is refused and the model is asked to remove one, because dropping the oldest silently could lose what matters most.
- **Why refuse a file with other text in it?** So that pointing the tool at `AGENTS.md` by mistake stops with an error instead of rewriting it as a list.

## Use it

Load the notes when a session starts, then run every `memory` call.

```python
from auto_memory import auto_memory, auto_memory_tool, memory_prompt, AutoMemoryError

path = "/home/me/.my-agent/memory.md"     # one file per user or per project
system = "You are a coding assistant.\n\n" + memory_prompt(path)
# ... in the agent loop, after reply = llm(messages, [auto_memory_tool()] + other_tools):
for call in reply["message"].get("tool_calls", []):
    if call["function"]["name"] == "memory":
        try:
            text = auto_memory(path, call["function"]["arguments"])["text"]
        except AutoMemoryError as e:
            text = str(e)   # the error text is written for the model
        messages.append({"role": "tool", "tool_call_id": call["id"], "content": text})
```

## Code

The same function in three languages. Each file stands alone and writes the same file format.

{{code}}

## On local models

Slips a small model is likely to make, each with a scripted test. No local model has been run against this function yet.

- **Names from other tools:** A model that sends `fact`, as Gemini CLI's tool uses, is told to rename it and gets it right on the retry.
- **List bullets:** A leading `- ` is dropped (CHECK line 2), so the file never holds `- - ...`.
- **The text to remove sent as `note`:** For `remove` it can only mean one thing, so it is used (pseudocode line 9).
- **Saving a pasted token:** The note is refused each time and the file stays as it was.

## How it was tested

{{verified}}

## In real tools

Six sources on the same job, and what each documents. Nothing here is copied from them.

- **Claude Code:** Auto memory is documented as notes Claude writes in a per-project folder, with a `MEMORY.md` index whose first 200 lines or 25KB load at session start. [Memory](https://code.claude.com/docs/en/memory)
- **Claude API:** The memory tool is documented as file commands your code runs under `/memories`, with path checks, size caps and stripping of sensitive data left to you. [Memory tool](https://platform.claude.com/docs/en/agents-and-tools/tool-use/memory-tool)
- **Codex CLI:** Memories are documented as written in the background from idle past chats, off by default, with secrets redacted. [Memories](https://learn.chatgpt.com/docs/customization/memories?surface=cli)
- **Gemini CLI:** `save_memory` was documented as appending one `fact` as a bullet under `## Gemini Added Memories` in `GEMINI.md`, with no update or remove. [Memory tool](https://github.com/google-gemini/gemini-cli/blob/c7237f0c795cde3f7b1efdb69dd6d16890266fff/docs/tools/memory.md)
- **Cline:** Memory Bank is documented as a method, not a tool. Custom instructions have the agent keep Markdown files such as `progress.md` in `memory-bank/`. [Memory Bank](https://docs.cline.bot/best-practices/memory-bank)
- **opencode:** Its docs describe no memory tool. Its rules page documents `AGENTS.md` as the place for lasting guidance. [Rules](https://opencode.ai/docs/rules/)
