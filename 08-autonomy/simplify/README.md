# simplify

`simplify` asks a model for behaviour-preserving cleanups of a code change and returns them as exact search-and-replace edits, each checked in code.

Known as: `/simplify` (Claude Code), cleanup pass, refactoring pass, code simplification.

## What it does

A fresh change often leaves some mess, such as a loop a library call could replace. `simplify` sends the diff, and the changed files in full if you have them, to the model in one request and asks only for edits that keep the behaviour the same.

- Each edit is a file, a short reason, a *search* text copied from the file and the *replace* text that takes its place.
- ==An edit that fails a check is dropped and listed with its reason==, never repaired.
- It never writes a file. You apply the edits, run the tests, and put the files back if they fail.

```
edits     src/stats.py   "total = 0 / for item in items: ..."  ->  "return sum(item["price"] for item in items)"
dropped   #3 src/stats.py   the search text appears more than once in the file
```

## The problem

Free-text advice to "tidy this up" cannot be applied automatically. Asked for edits, a small model gets them slightly wrong in ways that are hard to see.

- **Edits that cannot be applied:** The search text has a typo, still carries the `+` signs from the diff, or matches three places. Applying it fails, or changes the wrong place.
- **Cleanups that change behaviour:** "Simplifying" a check away is a bug, and only the tests can catch it.
- **No bounds:** A big diff overflows the context window, and a long reply can carry dozens of edits to the same lines.

## Flowchart

The whole function at a glance. The loop checks the model's blocks one by one.

```flowchart
start: SIMPLIFY(diff, files, llm)
if: Diff blank? | yes: end: Return no edits
if: Diff over max_chars? | yes: end: Error
step: Collect each file's text, in full or from the diff
step: Ask the model once for search-and-replace blocks
if: Reply empty? | yes: end: Error
loop:
if: More blocks? | no: exit
if: Fails a check? | yes: step: Add it to dropped with the reason | again
step: Add it to edits
again:
end: Return edits and dropped
```

## Algorithm

The same path in words. Steps 1 to 3 build and send the request, and steps 4 to 6 turn the reply into edits that will apply.

1. **Check the inputs:** Every limit must be at least 1. A blank diff returns no edits, and a diff over `max_chars` is an error, because a clipped diff would hide part of the change. {lines 1-3}
2. **Collect the text:** Each file's edits are checked against its full text when you pass it, and otherwise against the new lines the diff shows. {line 4}
3. **Ask once:** Send the diff, then whole files in path order while the total fits in `max_chars`. An empty reply is an error. {lines 5-7}
4. **Read the blocks:** Clip the reply to `max_reply_chars` and read each block, mending a path copied from the diff header or left out. {lines 8-11}
5. **Check each edit:** The block must be finished and name a known file, and its search text must be non-blank, differ from the replacement, and appear exactly once. {lines 12, 18-25}
6. **Keep or drop:** An edit that overlaps an earlier one, or comes after `max_edits` were kept, is dropped too. {lines 13-17}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
SIMPLIFY(diff, files, llm, max_edits, max_chars, max_reply_chars)
 1  if any limit < 1 then error
 2  if diff is blank then return no edits, nothing dropped
 3  if length(diff) > max_chars then error         ▷ pass one file's diff at a time
 4  texts ← NEW-LINES(diff), then files on top     ▷ full text wins over the diff
 5  ask ← diff + each file in path order while the total fits + "at most max_edits"
 6  reply ← llm([system: SYSTEM, user: ask], no tools)
 7  if reply.content is blank then error           ▷ says "thinking" if cut off
 8  edits, dropped, spans ← [], [], []
 9  for each block b, numbered n, in BLOCKS(reply clipped to max_reply_chars) do
10      path ← b.file without a/ or b/, or the only file if b.file is empty
11      text ← texts[path];  if text uses CRLF then b.search, b.replace use CRLF too
12      reason ← CHECK(b, text)
13      if reason = "" and b.search overlaps a kept span then reason ← overlap
14      if reason = "" and length(edits) = max_edits then reason ← over the limit
15      if reason ≠ "" then append (n, path, reason) to dropped
16      else append (path, b.search, b.replace, b.why) to edits; add its span
17  return edits, dropped

CHECK(b, text)
18  if b has no end marker then return "cut off"
19  if text = none then return "not in the diff or in files"
20  if b.search is blank then return "empty"
21  if b.search = b.replace then return "no change"
22  if b.search is not in text and every line starts with + then return "+ signs"
23  if b.search is not in text then return "not found"
24  if b.search is in text twice, overlapping copies too, then return "not unique"
25  return ""
```

`NEW-LINES` keeps each file's context and added lines, with hunks kept apart so a search cannot span a gap. `BLOCKS` reads the `FILE:`, `WHY:` and `SEARCH`/`REPLACE` markers and ignores everything else.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Search-and-replace blocks, or JSON?** Blocks. Code inside a JSON string needs every quote and line break escaped, which small models often get wrong. Aider documents the same block format. The cost is a small parser.
- **Return the edits, or write them?** ==Return them, and never touch a file.== Only the caller's tests can catch a cleanup that changes behaviour.
- **Repair a bad edit, or drop it?** Drop it, with a reason. A repaired search text is a guess, and a wrong guess edits the wrong lines. The reasons are short enough to send back for a second try.
- **Exactly once, or the first match?** Exactly once, counting overlapping copies. An edit that matches two places is ambiguous.
- **Full files, or the diff alone?** Either works. Full files give the model context and let the "exactly once" check cover the whole file. With the diff alone it covers only the lines shown, so whatever applies the edit must check again.
- **How is it different from `code-review`?** `simplify` keeps behaviour the same and looks at quality, such as duplication, dead code and needless layers. `code-review` looks for behaviour that is wrong. Kept apart, every edit here has one test of success, which is that the tests still pass.
- **Must an edit stay inside the changed lines?** The prompt asks for it, but the code checks only the file, because a line-level check would reject a good edit that reuses an existing helper. The files you pass set the scope.

## Use it

Pass the diff and the files it changed, apply what comes back, then let the tests decide. `edit-file` can also apply the edits, checking them once more.

```python
import subprocess
from llm import make_llm          # 00-start-here/client/llm.py
from simplify import simplify
def git(*args): return subprocess.run(["git", *args], capture_output=True, text=True).stdout
llm = make_llm("http://localhost:8080/v1", "my-model")
files = {p: open(p).read() for p in git("diff", "--name-only", "--diff-filter=d").split()}
for e in simplify(git("diff"), files, llm)["edits"]:
    open(e["file"], "w").write(open(e["file"]).read().replace(e["search"], e["replace"], 1))
if subprocess.run(["pytest", "-q"]).returncode != 0:       # the cleanup broke something
    for path, text in files.items():
        open(path, "w").write(text)                         # so put every file back
```

## Code

The same function in three languages. Each file is complete on its own, so copy one, pass in your model, and call it.

{{code}}

## On local models

Small models on your own machine fail in ways large hosted ones rarely do. These are the failures this function was written around.

- **Search text copied from the diff:** A small model often keeps the `+` signs. The reason says so (pseudocode line 22), which helps more than "not found" if you send it back.
- **The path is wrong or missing:** A `b/` from the diff header is removed, and a block with no `FILE:` line gets the only file there is (pseudocode line 10).
- **Markdown around the blocks:** Code fences, bold labels such as `**FILE:**` and prose between blocks are ignored.
- **Thinking eats the output:** An empty reply is an error that says so. A reply cut off part-way keeps its finished blocks (pseudocode line 18).
- **A "cleanup" that changes behaviour:** No check in code can see this. The tests are the check.
- **Measured on Qwen3.5-2B:** The model answered NONE every time, both for a minimal change, which is right, and for a loop that `sum()` could replace, which it missed. It suggested nothing harmful, but also nothing useful, so use a larger model for this pass.

## How it was tested

{{verified}}

## In real tools

Five tools and what their public docs say. Nothing here is copied from them.

- **Claude Code:** `/simplify` is documented as reviewing changed code for cleanups and applying them, with four review agents (reuse, simplification, efficiency, abstraction) and no bug hunting, which `/code-review` covers. [Commands](https://code.claude.com/docs/en/commands), [Review locally](https://code.claude.com/docs/en/code-review-local)
- **Aider:** Its "diff" edit format is documented as search/replace blocks. Its prompt asks for a SEARCH section that matches character for character and replaces only the first match, where this function drops an edit that matches twice. [Edit formats](https://aider.chat/docs/more/edit-formats.html), [editblock_prompts.py](https://github.com/Aider-AI/aider/blob/main/aider/coders/editblock_prompts.py)
- **Codex CLI:** Its review is documented as reporting prioritised findings without modifying the working tree. [Codex CLI features](https://developers.openai.com/codex/cli/features)
- **opencode and Gemini CLI:** Neither documents a built-in cleanup command. Their custom-command docs show a review prompt that embeds `git diff --cached` (opencode) and a `/refactor:pure` command (Gemini CLI). [opencode commands](https://opencode.ai/docs/commands), [Gemini CLI custom commands](https://geminicli.com/docs/cli/custom-commands/)
