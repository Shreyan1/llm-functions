# session-diff

`session-diff` shows every file an agent changed in a session as a unified diff against the copy saved before its first edit.

Known as: `/diff` (Claude Code, Codex CLI, Aider), diff viewer (opencode), Compare (Cline), session changes, unified diff.

## What it does

`session-diff` answers "what did the agent change?" It compares the "before" copies that `checkpoints` saved with the files as they are now. No model calls, and no git.

- **One diff per file:** A unified diff, the `---`, `+++` and `@@` format of `diff -u` and `git diff`, with three unchanged lines around each change.
- **A summary line per file:** The status (added, changed or deleted) and the lines added and removed, then a total.
- **Notes instead of diffs:** For binary files, very large ones, and ones whose only change is their line endings.

For example, after a session that edited, created and deleted one file each:

```
added a_new.md +2 -0
deleted old.txt +0 -2
changed src/b.py +1 -1
3 files changed, +3 -3
```

## The problem

An agent can touch a dozen files in one session, and its replies rarely list them all. Without a record of each file as it was, the user has two poor options.

- **Reading git:** `git diff` mixes the agent's edits with the user's own uncommitted work, and does nothing outside a repository.
- **Trusting the transcript:** Tool calls show what the model asked for, not what ended up on disk. A rewrite that changed one line looks like a new file.

Comparing saved copies with the files on disk gives ==the net change of the session==, file by file.

## Flowchart

The whole function at a glance. Each path is left out, noted, diffed, or an error.

```flowchart
start: SESSION_DIFF(root, saved, limits)
loop:
if: More paths, in sorted order? | no: exit
step: Read the saved copy and the file as it is now
if: Saved copy missing? | yes: end: Error
if: Both sides the same? | yes: step: Leave the file out | again
if: Too big, binary or only line endings? | yes: step: Add the file with a note | again
step: Find the shortest edit script (Myers)
if: More than max_changes lines changed? | yes: step: Add the file as too large | again
step: Add the file with its counts and hunks
again:
end: Return files, totals and the summary
```

## Algorithm

The same path in words. Steps 1 to 3 decide what changed, steps 4 and 5 describe it, and step 6 adds it up.

1. **Order:** Take the paths in code point order, so all three languages list files alike. {line 2}
2. **Read:** Read the saved copy (none for a new file) and the file now (none if it is gone or no longer a regular file). A missing copy is an error, because the diff would be silently wrong. {lines 3-7}
3. **Classify:** Leave the file out if both sides match, as for a file changed back. Otherwise it is added, deleted or changed. {lines 8-10}
4. **Report:** Give a note instead of a diff for a side over `max_bytes`, a NUL byte or invalid UTF-8, or a change of line endings alone. {lines 11-14}
5. **Diff:** Find the shortest edit script, the fewest lines removed and added that turn one side into the other. Past `max_changes` the file is reported as too large. {lines 15-20}
6. **Summarise:** Add up the counts, and write a line per file and the total. {lines 21-24}

## Pseudocode

The exact version. Line numbers on this page refer to `SESSION_DIFF` unless another procedure is named.

```pseudocode
SESSION_DIFF(root, saved, max_bytes, max_changes)
 1  files, added, removed ← [], 0, 0
 2  for each path in sorted keys of saved do          ▷ code point order
 3      before ← null                                  ▷ null: did not exist
 4      if saved[path] ≠ null then
 5          if saved[path] is not a file then error "saved copy not found"
 6          before ← the bytes of saved[path]
 7      after ← the bytes of root/path if it is a file, else null
 8      if before = after then continue                ▷ nothing to show
 9      status ← "added" if before = null, "deleted" if after = null, else "changed"
10      f ← {path, status, added: 0, removed: 0, note: "", diff: ""}
11      if either side is over max_bytes then f.note ← "too large to diff"
12      else if either side has a NUL byte or bad UTF-8 then f.note ← BINARY
13      else if status = "changed" and the two match with CRLF read as LF then
14          f.note ← "only line endings changed"
15      else
16          script ← EDIT_SCRIPT(LINES(before), LINES(after), max_changes)
17          if script = null then f.note ← "too large to diff"
18          else
19              f.added, f.removed ← the number of "+" and "−" entries in script
20              f.diff ← HEADERS(f) + HUNKS(script)    ▷ "" when there are no hunks
21      append f to files; add f.added and f.removed to the totals
22  summary ← for each f, its status, path, and "+a −r" or its note
23  append "n files changed, +added −removed" or "no files changed"
24  return {files, added, removed, summary}
```

```pseudocode
EDIT_SCRIPT(a, b, max_changes)
 1  if a or b is empty then return a as "−" lines, then b as "+" lines
 2  n, m ← length(a), length(b)
 3  v[1] ← 0; trace ← []                   ▷ v[k]: furthest x on diagonal k = x − y
 4  for d ← 0 to min(n + m, max_changes) do       ▷ d: lines changed so far
 5      append a copy of v to trace
 6      for k ← −d to d step 2 do
 7          if k = −d or (k ≠ d and v[k − 1] < v[k + 1]) then
 8              x ← v[k + 1]                                ▷ add a line of b
 9          else x ← v[k − 1] + 1                           ▷ remove a line of a
10          y ← x − k
11          while x < n and y < m and a[x] = b[y] do x, y ← x + 1, y + 1
12          v[k] ← x
13          if x ≥ n and y ≥ m then return BACKTRACK(trace, a, b)
14  return null                                    ▷ more than max_changes
```

Behind these lines:

- `BACKTRACK` walks `trace` back one change per round, then puts each run's removed lines before its added ones, as `diff -u` does.
- `HUNKS` keeps three unchanged lines around each change and joins changes six or fewer lines apart into one hunk. A last line without a newline is followed by `\ No newline at end of file`.
- `LINES` splits after each `\n` and keeps it, so a `\r` stays part of its line.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Which diff algorithm?** Myers' greedy algorithm (1986), written by hand in each language. It finds the fewest changed lines, and its work grows with file length times changes, so a small edit to a large file is cheap. A longest-common-subsequence table needs memory of length times length. No library, because `difflib` aligns lines differently from TypeScript and Rust libraries, and the three must print the same bytes.
- **Why two limits?** `max_bytes` (1,000,000) caps the text searched, and `max_changes` (1,000) caps the search rounds, whose saved state grows with the square of that cap. Past either, the file is listed as too large.
- **Which "before"?** The copy the caller passes. The oldest copy of each path covers the whole session; one checkpoint's copies cover one prompt.
- **What counts as the agent's change?** Only paths its edit tool recorded. ==A recorded file changed later by the user or a shell shows its current state==, so their changes appear too. Files changed only through the shell are not listed.
- **Why report line endings?** A CRLF file rewritten with LF differs on every line, and a full diff hides that one fact.

## Use it

Build `saved` from the store that `checkpoints` keeps, oldest copy first, then print the summary and the patch.

```python
import json
from session_diff import session_diff
STORE, ROOT = "/home/me/.agent/checkpoints/app", "/work/app"    # as given to checkpoints

saved = {}
for c in reversed(json.load(open(STORE + "/index.json"))["checkpoints"]):   # oldest wins
    for f in c["files"]:
        saved[f["path"]] = f["saved"] and STORE + "/copies/" + f["saved"]
out = session_diff(ROOT, saved)
print(out["summary"])
print("".join(f["diff"] for f in out["files"]))
```

## Code

The same function in three languages. Each file is complete on its own and prints the same diff, byte for byte.

{{code}}

## On local models

Small models edit files in ways large hosted ones rarely do.

- **Rewriting a whole file to change one line:** Only the lines that differ appear, because content is compared, not tool calls.
- **Dropping the last newline:** The hunk shows `\ No newline at end of file`, which explains a later tool's complaint.
- **Flipping line endings:** A model rewriting a Windows file usually writes LF. The note says so instead of a diff of every line.
- **Editing through the shell:** `sed -i` and `echo > file` are not recorded by `checkpoints`, so those files are missing. Give the model a write tool.

## How it was tested

{{verified}}

The Python version also matched `difflib` and `diff -u` hunk for hunk on 500 files of 200 lines with one to four random edits (2026-12-08). On 4,000 random small inputs each diff rebuilt the new text and was never longer than `difflib`'s. A joined patch applied with `git apply`.

## In real tools

Five tools that show session changes, from their public docs. Nothing here is copied from them. Most compare with git, while this function needs no repository.

- **Claude Code:** [`/diff`](https://code.claude.com/docs/en/interactive-mode) is documented as listing changed files with line counts against `HEAD`, plus a view per turn built from Claude's own file edits.
- **Codex CLI:** [`/diff`](https://learn.chatgpt.com/docs/developer-commands?surface=cli) is documented as showing the Git diff, staged, unstaged and untracked files included.
- **Aider:** [`/diff`](https://aider.chat/docs/usage/commands.html) is documented as displaying the diff of changes since the last message.
- **opencode:** The [diff viewer](https://opencode.ai/docs/keybinds) is documented with scopes All, Committed, Uncommitted and Last turn, and [snapshots](https://opencode.ai/docs/snapshots/) as taken before each model call.
- **Cline:** [Checkpoints](https://github.com/cline/cline/blob/main/docs/core-workflows/checkpoints.mdx) are documented as shadow git commits after each tool use, with Compare opening a diff of a checkpoint.
