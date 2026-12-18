# edit-file

`edit-file` is a model-callable tool that changes a file by replacing one exact piece of its text, with errors that explain each failed match.

Known as: Edit tool (Claude Code), exact string replacement, search-and-replace edit.

## What it does

A model can only change a file by calling a tool. `edit-file` is that tool in two parts. `edit_file_tool()` returns the ==tool definition the model reads==, and `edit_file` is the handler that runs each call.

The model names a file, copies a short piece of its text into `old_text`, and gives the `new_text` to put in its place. The handler replies with a short confirmation or an error, both written for the model. An empty `old_text` creates a new file. No model calls. For example:

```python
edit_file("app.py", "PORT = 8080", "PORT = 9090")   ->  "Replaced 1 occurrence in app.py."
```

## The problem

There are three common ways to let a model change a file, and each fails differently on a small model:

- **Rewriting the whole file:** The model has to copy every unchanged line. Small models drop lines, tidy code they were not asked to touch, or stop halfway when they run out of output tokens.
- **Sending a diff:** A diff needs exact line numbers and counts in its headers, which models often get wrong.
- **Exact replacement:** The model sends only the lines that change, with no numbers to get wrong. But ==models copy whitespace slightly wrong==, so the text they send often does not quite match the file.

This function uses exact replacement. Most of its code handles that weakness, so a near miss is repaired safely or explained.

## Flowchart

The whole function at a glance. Each exit on the right either makes the edit or returns an error the model can act on.

```flowchart
start: EDIT_FILE(path, old, new)
if: Old = new, or path outside project? | yes: end: Error
if: File missing? | yes: end: Create it if old is empty, else error
step: Read as UTF-8; give old and new the file's line endings
if: Exact copy found? | yes: end: Replace and save; several need replace_all
if: One match, trailing spaces ignored? | yes: end: Replace those lines and save
if: New text already in the file? | yes: end: Error: already applied
step: Look for line numbers, other indentation, a similar line
end: Error that explains the miss
```

## Algorithm

The same path in words. Steps 1 to 3 check the call and prepare the text, steps 4 and 5 try to make the edit, and step 6 explains why it could not.

1. **Check:** Refuse an edit that changes nothing. Then resolve the path, following links, and refuse it if it ends up outside the project, because the model chooses the path. {lines 1-3}
2. **Create:** If the file is missing and `old` is empty, create it, as long as its directory exists. An existing file is never overwritten this way, because one confused call could wipe a file the model never read. {lines 4-7}
3. **Read:** Decode the file as UTF-8, or refuse it, since re-encoding a binary file would damage it. Give `old` and `new` the file's line endings, because the model almost always sends `\n`. {lines 8-11}
4. **Exact match:** If `old` appears once, replace it. If it appears several times, replace every copy only when `replace_all` is set; otherwise say how many there are. {lines 12-14}
5. **One repair:** Compare whole lines with trailing whitespace ignored. If exactly one place matches, replace those lines and say so in the reply; more than one is an error. {lines 15-20}
6. **Explain the miss:** Nothing is written. Name the likely mistake, such as the edit already being made, line numbers being copied, the indentation differing, or a similar line existing. Otherwise just say it was not found. {lines 21-28}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
EDIT_FILE(path, old, new, replace_all, root)
 1  if old = new then error SAME
 2  target ← real path of root/path, links followed even to a missing file
 3  if target is outside root then error OUTSIDE
 4  if target does not exist then
 5      if old ≠ "" or its directory is missing then error
 6      write new to target; return "Created"
 7  if target is a directory or old = "" then error
 8  text ← target read as UTF-8, or error NOT_UTF8
 9  eol ← "\r\n" if text contains "\r\n" else "\n"
10  old, new ← old, new with every line ending set to eol
11  if old = new then error SAME
12  n ← number of copies of old in text
13  if n > 1 and not replace_all then error MANY(n)
14  if n ≥ 1 then SAVE(text with every copy replaced); return "Replaced n"
15  wanted ← lines of old; lines ← lines of text
16  found ← FIND(lines, wanted, trailing whitespace ignored)
17  if |found| > 1 then error LOOSE(|found|)
18  if |found| = 1 then
19      SAVE(text with those whole lines replaced by new)
20      return "Replaced 1 (matched after ignoring trailing whitespace)"
21  if length(trim(new)) ≥ 20 and text contains new then error ALREADY
22  if every non-blank line of wanted starts with a line number
23          and FIND(lines, wanted without the numbers) ≠ ∅ then error NUMBERS
24  if FIND(lines, wanted, all outer whitespace ignored) has one place p then
25      error INDENT(first line from p where file and wanted differ)
26  if some line of text contains the first non-blank line of wanted then
27      error NEAR(that line)
28  error NOT_FOUND
```

Two helpers do the line work:

- `FIND` lists every place where the lines match once both sides go through the same key (trailing whitespace removed, for example). It finds nothing when every wanted line is blank, because blank lines alone match too many places.
- `SAVE` keeps the final newline if the file had one, because models often drop it when they edit the last line. It creates a temporary file with a random name beside the file, only if nothing has that name yet, not even a link, so a link planted in the project cannot redirect the write. It gives that file the file's permissions, flushes it to disk and renames it over the file, so a crash leaves the old file or the new one, never half of each. If anything fails, the temporary file is removed. A hard link to the file keeps the old text.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Which near misses to repair?** Only ==line endings and trailing whitespace, at exactly one place==. A refused edit costs one more turn; an edit in the wrong place breaks the program, and nobody may notice until later.
- **Why no more fuzzy matching?** Loose matches have deleted large parts of files. opencode removed its nine loose matchers after such reports.
- **What about indentation and line numbers?** They are explained, never repaired. A wrong guess writes garbage, because other indentation breaks Python and a prefix like `3: ` can be real content.
- **What about zero or many matches?** They get different errors, because the fixes differ. Zero means copy again from the file; many means add surrounding lines or set `replace_all`.
- **What does an empty `old_text` do?** It creates a file, and never overwrites one.
- **How are paths checked?** After following links, even to a file that does not exist yet, so a path that is or passes through a link leading outside the project is refused, for editing and for creating.

## Use it

Send the tool definition with each request, run every `edit_file` call the model makes, and send back the result or the error text as the tool message.

```python
import json
from edit_file import edit_file, edit_file_tool, EditFileError

reply = llm(messages, [edit_file_tool()])
messages.append(reply["message"])
for call in reply["message"].get("tool_calls", []):
    try:
        args = json.loads(call["function"]["arguments"])
        result = edit_file(args["path"], args["old_text"], args["new_text"],
                           replace_all=args.get("replace_all") is True, root="/my/project")
    except (EditFileError, ValueError, KeyError, TypeError) as e:
        result = str(e)   # the error text is written for the model
    messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})
```

## Code

The same function in three languages. Each file is complete on its own, and all three keep their error texts in one table so the model sees the same words whichever one you use.

{{code}}

## On local models

Small models make copying mistakes that large hosted ones rarely do. These are the failures this function was written around.

- **Trailing spaces dropped or added:** Repaired when exactly one place matches, and the reply says so.
- **The same edit sent twice:** Small models often repeat an edit that already worked. The error says the new text is already there (pseudocode line 21), so the model reads the file instead of copying `old_text` again.
- **Tabs turned into spaces:** Not repaired. The error quotes both lines as JSON, so a tab shows as `\t`, which is usually enough for the next call.
- **CRLF files:** The model writes `\n`; the conversion works both ways, so ==the file stays CRLF==.
- **Line numbers copied into `old_text`:** The error says they are shown when a file is read but are not part of the file.
- **A partial match:** `PORT = 80` matches inside `PORT = 8080`. Exact matching cannot prevent this; the tool description asks for whole lines to make it rarer.

## How it was tested

{{verified}}

## In real tools

Three tools that solve the same problem, and what each does differently. Nothing here is copied from them.

- **Claude Code:** Documented as exact matching, once or with `replace_all`. [Tools reference](https://code.claude.com/docs/en/tools-reference#edit-tool-behavior)
- **opencode:** A public pull request removed loose matching after it deleted content, and empty-`oldString` overwrites (one seen with Gemma 4). [PR 30932](https://github.com/anomalyco/opencode/pull/30932)
- **Codex:** Finds patch context exactly, then ignoring trailing whitespace, then trimmed, then with plain punctuation. [seek_sequence.rs](https://github.com/openai/codex/blob/main/codex-rs/apply-patch/src/seek_sequence.rs)
