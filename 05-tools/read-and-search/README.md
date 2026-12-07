# read-and-search

`read-and-search` gives a model three read-only file tools, to read files, search their contents and find them by name, without leaving the project.

Known as: Read, Grep and Glob (Claude Code), read, grep and glob (opencode), read_file and grep_search (Gemini CLI), file tools, code search.

## What it does

A model cannot open files. It asks through tools, and the agent runs each call and sends back the text. `read_and_search_tools()` returns the three tool definitions the model reads, and `read_and_search(name, arguments)` runs one call and returns ==a text written for the model==, or raises an error whose text is written for the model too.

- **`read_file`** returns numbered lines, of the whole file or a range, with a note when the reply was cut.
- **`search_files`** lists each line that matches a pattern as `path:line: text`, skipping `.git`, `node_modules` and similar folders.
- **`find_files`** lists the files whose names match a pattern such as `*.py`.

For example, a search for `todo` in a small project replies:

```
README.md:4: TODO: write the docs
src/util/text.py:2:     return text.upper() + "!"  # TODO: handle None
```

## The problem

An agent that cannot look at the code guesses. A careless file tool hurts a small model in ways a large one shrugs off.

- **The context fills up:** One large file, or a search that matches ten thousand lines, can fill a local model's whole window.
- **Bad arguments give silent nonsense:** Small models send `"10"` for `10`, guess names such as `file_path`, and write patterns with unbalanced brackets. A tool that quietly does something else leaves the model confused.
- **Paths escape:** The model chooses the path, so `../../.ssh/id_rsa` or a link pointing outside the project must be refused.

## Flowchart

The whole function at a glance. Every error goes back to the model as the tool result, so it can fix the call.

```flowchart
start: READ_AND_SEARCH(name, arguments, root)
if: Unknown tool or bad arguments? | yes: end: Error that shows a correct call
step: Resolve the path, following links
if: Outside the project, or missing? | yes: end: Error
if: read_file? | yes: end: Numbered lines from start_line, cut to the caps
step: Compile the pattern: a regular expression or a file name
step: Walk the files in name order, skipping .git and the like
step: Keep each matching line, or each matching file name
step: Cut the list to max_results and max_bytes
end: Return the list with a note on what was left out
```

## Algorithm

The same path in words. Steps 1 and 2 check the call, step 3 reads, and steps 4 to 6 search or find.

1. **Check the call:** The tool must be one of the three, and each argument must have the type its definition gives. A wrong type is an error saying what to send, because a guess could read the wrong lines. {lines 1-5}
2. **Resolve the path:** Join it to the project folder, remove `.` and `..`, and follow links if it exists. Anything outside is refused before it is looked at, so a path such as `../x` gets the same answer whether or not it exists. {lines 6-8}
3. **Read:** Number the lines from `start_line` to `end_line`, cut long lines, and stop at `max_lines` lines or `max_bytes` bytes. A reply that stops early ends by naming the `start_line` to read next, as the `READ_FILE` block shows. {line 9}
4. **Compile:** Turn the pattern into a short list of steps. Anything the matcher does not support is an error that names it, rather than a search that quietly finds nothing. {lines 10-12}
5. **Walk and match:** Visit the files in name order, without following links or entering `.git` and similar folders. Keep each matching line, or each matching file name, and stop one past `max_results`. {lines 13-20}
6. **Cut and report:** Keep as many rows as fit in `max_results` and `max_bytes`. Notes say when rows were left out or the walk stopped early, so the model narrows the search. {lines 21-25}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
READ_AND_SEARCH(name, arguments, root, max_lines, max_bytes, max_results, max_files)
 1  if name is not read_file, search_files or find_files then error NO_TOOL
 2  args ← arguments parsed as JSON, or error NOT_JSON if not an object
 3  for each parameter p in the tool's definition do
 4      if p is required and args[p] is missing or "" then error MISSING
 5      if args[p] is given with another type then error TYPE    ▷ "10" is not 10
 6  full ← root/path with . and .. removed, links followed if it exists
 7  if full is outside root then error OUTSIDE
 8  if full does not exist then error NOT_FOUND
 9  if name = read_file then return READ_FILE(full, args.start_line, args.end_line)
10  if name = search_files then pattern ← COMPILE(args.pattern, args.literal)
11  else pattern ← GLOB(args.pattern)                 ▷ matches file names only
12  fold ← args.pattern has no capital letters        ▷ smart case
13  files, stopped ← WALK(full, max_files)            ▷ name order, no links
14  rows ← [ ]
15  for each file in files while length(rows) ≤ max_results do
16      if name = find_files and MATCH(pattern, name of file, true) then
17          append file to rows
18      if name = search_files and file is text then
19          for each line n of file while length(rows) ≤ max_results do
20              if MATCH(pattern, line, fold) then append "file:n: line" to rows
21  shown ← FIT(rows[0 .. max_results), max_bytes)
22  out ← rows[0 .. shown), or "No matches ..." if shown = 0
23  if shown < length(rows) then append SHOWING_ONLY(shown) to out
24  if stopped then append LOOKED_AT_ONLY(max_files) to out
25  return out joined by line breaks
```

```pseudocode
READ_FILE(full, start, end)
 1  if full is a folder then error IS_DIR
 2  lines ← lines of full, or error BINARY if not UTF-8 or it has a zero byte
 3  if end < start then error ORDER
 4  if start > length(lines) then error PAST_END
 5  last ← min(end, length(lines)); stop ← min(last, start + max_lines − 1)
 6  rows ← "n| line" for n from start to stop, each line cut at 500 characters
 7  rows ← the first FIT(rows, max_bytes) rows; shown ← start + length(rows) − 1
 8  more ← "Call read_file with start_line shown + 1" if shown < last
 9  if start > 1 or shown < length(lines) then append "[Showing lines ...more]"
10  return rows joined by line breaks
```

```pseudocode
MATCH(alternatives, line, fold)
 1  for each alternative A in alternatives do
 2      active ← { }
 3      for pos ← 0 to length(line) do
 4          add 0 to active                            ▷ a match may start anywhere
 5          for i ← 0 to length(A) − 1 do              ▷ steps that read nothing
 6              if i ∈ active and A[i] is optional, or ^ at 0, or $ at the end then
 7                  add i + 1 to active
 8          if length(A) ∈ active then return true
 9          next ← { }
10          for each i ∈ active where A[i] reads a character that line[pos] fits do
11              add i + 1 to next; if A[i] repeats then add i to next
12          active ← next
13  return false
```

`FIT` counts how many rows fit in `max_bytes` of UTF-8, and is never less than one, so a reply is never empty.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Why write a regular expression matcher?** Rust's standard library has none, and the three languages must agree on every match. ==It runs all alternatives at once==, as Russ Cox describes, so no pattern can make a search slow. It covers `. * + ? \d \w \s ^ $` and `|`, and refuses groups, brackets and counts by name.
- **Repair a bad argument, or refuse it?** Refuse it, with a correct call in the error. A model told to drop the quotes stops sending them, while a silent repair hides the mistake.
- **Which case rules?** Smart case, as in ripgrep. A pattern with no capitals ignores case, so `todo` finds `TODO`. File names always ignore case.
- **Why match only file names in `find_files`?** One rule is easier for a small model than full glob syntax. Folders go in `path`, a pattern with `/` is an error saying so, and a leading `**/` is dropped.
- **Which folders are skipped?** A fixed list such as `.git`, `node_modules` and `.venv`, not `.gitignore`, which would need a parser of its own.
- **How big may a reply be?** 20,000 bytes and 100 rows by default, about 5,000 tokens, sized for a small local window.
- **Why name order?** Other tools sort by modification time. Name order is the same on every run and in every language.

## Use it

Send the three definitions with each request, run every call, and send back the text or the error.

```python
from read_and_search import read_and_search, read_and_search_tools, ReadAndSearchError

reply = llm(messages, read_and_search_tools())
messages.append(reply["message"])
for call in reply["message"].get("tool_calls", []):
    try:
        text = read_and_search(call["function"]["name"], call["function"]["arguments"], root="/my/project")
    except ReadAndSearchError as e:
        text = str(e)   # the error text is written for the model
    messages.append({"role": "tool", "tool_call_id": call["id"], "content": text})
```

## Code

The same function in three languages. Each file stands alone and keeps every error text in one table, so the model sees the same words in each.

{{code}}

## On local models

Small models misuse file tools in a few repeatable ways. These are the ones this function was written around.

- **Numbers in quotes:** `"start_line": "10"` gets "a line number of 1 or more, without quotes, such as 10". `10.0` is accepted, because JSON allows it.
- **Names from other tools:** `file_path` and `offset` come from other agents. A missing `path` gets a correct call, and an unknown name is ignored.
- **Plain text as a pattern:** `print(` gets a hint to escape the bracket or set `literal`, not a regex library's error.
- **Too much at once:** Every reply is cut to `max_bytes`, and a cut reply says how to get the rest.
- **Guessed paths:** A missing file gets "Use find_files to look for it by name".

## How it was tested

{{verified}}

## In real tools

Three tools that solve the same problem, and what each is documented as doing. Nothing here is copied from them.

- **Claude Code:** Read is documented as returning line numbers and at most 25,000 tokens a call, Grep as built on ripgrep, and Glob as sorted by modification time and capped at 100 files. [Tools reference](https://code.claude.com/docs/en/tools-reference)
- **opencode:** read is documented as limited to 2,000 lines and 50 KiB a page, and grep as a regular expression unless `literal` is true. [Tools](https://opencode.ai/docs/tools)
- **Gemini CLI:** glob is documented as listing the newest files first, and grep_search as using `git grep` where it can. [File system tools](https://github.com/google-gemini/gemini-cli/blob/main/docs/tools/file-system.md)
