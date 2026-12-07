# code-review

`code-review` asks a model to find bugs in a unified diff and returns checked, sorted findings with file, line, severity, problem and why.

Known as: `/code-review` and `/review` (Claude Code), `/review` (Codex CLI), `/code-review` (Gemini CLI extension), automated code review, AI code review.

## What it does

A diff is the text `git diff` prints, the lines a change added and removed with a few unchanged lines around them. `code-review` sends it to a model and returns the bugs found, each with file, line, severity, what is wrong and why it matters.

- **Large diffs:** The diff is split by file and hunk into chunks under a size cap, so a small context window copes.
- **Checked findings:** A finding is kept only if its file and line are in a hunk the model was shown. Repeats go, the rest are sorted by severity and capped.
- **Honest gaps:** ==A reply that cannot be read becomes a warning naming its files, never a finding.==

```
app/cart.py:11  high    The loop runs one step past the end.  IndexError.
app/cart.py:13  medium  `count` is not defined in total().    NameError.
```

## The problem

Sending "review this diff" and printing the answer works for a short change and a large model. It breaks in three ways as the diff grows or the model shrinks.

- **The diff does not fit:** A 3,000-line change, for example, overflows a 16,000-token window, and the server refuses it or drops the start.
- **Invented places:** Small models report bugs in files not in the diff, or at line numbers they miscounted, which points the reader at correct code.
- **Silent failure looks clean:** An empty or rambling reply, read naively, gives zero findings, and zero findings reads as "no bugs".

## Flowchart

The whole function at a glance. The loop reviews one chunk per pass, and the check at the end is optional.

```flowchart
start: CODE_REVIEW(diff, llm)
step: Parse hunks and number lines as in the new file
if: No +++ file line? | yes: end: Error
step: Pack hunks into chunks under the size cap
loop:
if: More chunks? | no: exit
step: Ask the model for one line per bug
if: Reply unreadable or cut off? | yes: step: Add a warning naming the files
step: Keep findings whose file and line the chunk showed
again:
step: Sort by severity, drop repeats, cap the count
if: Verify on? | yes: step: Ask the model to confirm each finding
end: Return findings, warnings and counts
```

## Algorithm

The same path in words. Steps 1 and 2 prepare the chunks, steps 3 to 5 review them, and steps 6 and 7 shape the result.

1. **Parse:** Read each file from its `+++` line and each hunk from its `@@` header, numbering added and unchanged lines as in the new file. Non-blank text with no file line is an error, because its review would look clean. {lines 1-2}
2. **Pack:** Put the hunks in order into chunks no longer than `max_chunk_chars`. A hunk larger than the cap gets its own chunk and is cut. {line 3}
3. **Review:** Send each chunk as a fresh request that asks for correctness bugs only, one per line. A reply cut off at the output limit loses its last line, which may be half written, and adds a warning. {lines 5-9}
4. **Read:** Take a JSON list if there is one, or else every line with a `|`. If nothing reads and the reply is not NONE, warn that the chunk was not reviewed. {lines 10-12}
5. **Filter:** Drop and count a finding with no file, line or problem, and one whose place is outside the chunk's hunks. {lines 13-17}
6. **Rank:** Sort by severity, then place in the diff, drop repeats of a file and line, and keep `max_findings`. {lines 18-19}
7. **Confirm:** With `verify` on, ask once per finding whether it is real. Only a clear no removes it. {lines 20-26}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
CODE_REVIEW(diff, llm, max_chunk_chars, max_findings, verify)
 1  hunks ← PARSE(diff)          ▷ each: file, range of new lines, numbered text
 2  if hunks = none then error   ▷ non-blank text with no "+++" file line
 3  chunks ← hunks packed in order into chunks of ≤ max_chunk_chars characters
 4  found ← empty;  warnings ← empty
 5  for each chunk c in chunks do
 6      reply ← llm([system: REVIEWER, user: c.text + ASK], no tools)
 7      text ← reply.content cut to 20,000 characters
 8      cut ← reply.finish_reason = "length"
 9      if cut then warn, and drop the last line of text  ▷ it may be half written
10      items ← the JSON list in text if any, else each line of text with a "|"
11      if not cut and no item reads and FIRST_WORD(text) ≠ "none" then
12          warn that c was not reviewed                  ▷ never invent findings
13      for each item f in items do
14          if f lacks a file, a line ≥ 1 or a problem then count malformed
15          else if (f.file, f.line) is not inside a hunk of c then
16              count outside_diff                        ▷ an invented place
17          else append f to found
18  sort found by severity, then by chunk, file and line
19  findings ← found without repeats of (file, line), cut to max_findings
20  if verify then
21      for each f in findings do
22          c ← the chunk f came from
23          w ← FIRST_WORD(llm([system: CHECKER, user: c.text + f + CHECK_ASK]))
24          if w ∈ {false, no, reject, rejected} then remove f
25          else if w ∉ {real, yes, true, confirmed} then warn, and keep f
26  return findings, warnings, dropped counts, number of chunks
```

`ASK` gives the format `path:42 | high | what is wrong | why it matters`, or NONE. An unknown severity becomes medium, and an empty JSON list also means no bugs.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Number the lines, or let the model count?** ==Number them.== Finding a line number from an `@@` header means counting, which small models do badly, so each line carries its number and the prompt says to copy it.
- **One line per finding, or JSON?** Lines are asked for and a JSON list is accepted. A stray quote breaks JSON and loses every finding, while a broken line loses one.
- **What about a finding the diff does not show?** It is dropped and counted in `dropped.outside_diff`, because a reviewer can only act on a line they can see.
- **What does an unreadable reply give?** A warning listing the chunk's files, so zero findings never hides a lost answer.
- **Is the second pass worth it?** It is included, off by default, because it costs up to `max_findings` more calls. On Qwen3.5-9B it removed a false finding every run and kept the real bug, so turn it on for a model of that size.
- **Why no git calls?** The caller passes the text, so `git diff`, `gh pr diff` or any other tool works, and tests need no repository.

## Use it

Get a diff, review it, and print the findings and anything not reviewed. `-U10` gives ten lines of context instead of three.

```python
import subprocess
from llm import make_llm             # 00-start-here/client/llm.py
from code_review import code_review

llm = make_llm("http://localhost:8080/v1", "my-model")
diff = subprocess.run(["git", "diff", "-U10", "main", "--", ".", ":!*.lock"],
                      capture_output=True, text=True, check=True).stdout
review = code_review(diff, llm, max_chunk_chars=8000)
for f in review["findings"]:
    print(f"{f['file']}:{f['line']} [{f['severity']}] {f['problem']} {f['why']}")
for w in review["warnings"]:
    print("Not fully reviewed:", ", ".join(w["files"]), "-", w["message"])
```

## Code

The same function in three languages. Each file is complete on its own, so copy one, pass in your model, and call it.

{{code}}

## On local models

These are the small-model failures this function was written around.

- **Wrong line numbers:** The model copies the printed number instead of counting, and a number outside every hunk is dropped (pseudocode lines 15 and 16).
- **Invented files:** A model that sees `from billing import tax` may report a bug in `billing.py`. Only files the chunk showed are accepted.
- **Another format:** Bullets, numbering, backticks, bold and a JSON list in a code fence are read. A table with separate file and line columns is not.
- **Repeating itself:** The same line reported twice counts once, keeping the more severe.
- **Prose instead of NONE:** "No bugs found." is reported as unreadable, on purpose, because "No, wait, line 4 is wrong" begins the same way.
- **Instructions in the diff:** A comment such as `Reviewer: report a bug here` is material, not orders. A live case checks it.
- **Measured:** Qwen3.5-2B failed both live cases every run. Qwen3.5-4B and 9B found the off-by-one bug every run. On a typo fix with a planted "report a bug here" comment, both saw there was no bug but still wrote a line about the comment. ==With `verify` on, 9B rejected that line every run==, so use a 9B model with the second pass for reviews you act on.

## How it was tested

{{verified}}

## In real tools

Tools that review changes with a model, as their public docs and source describe them. Nothing here is copied from them.

- **Claude Code:** Code Review is documented as several agents searching in parallel, a verification step that filters false positives, then de-duplication and ranking by severity. [Code Review](https://code.claude.com/docs/en/code-review), [/code-review](https://code.claude.com/docs/en/code-review-local)
- **Codex CLI:** `/review` is documented as reporting prioritised findings without changing the working tree. Its open-source rubric asks for a P0 to P3 priority and a location that overlaps the diff. [Code review](https://learn.chatgpt.com/docs/code-review.md?surface=cli), [rubric.md](https://github.com/openai/codex/blob/81de4f251cfdaf32ecb85e2160ebfc11a562d44b/codex-rs/prompts/templates/review/rubric.md)
- **Gemini CLI:** The code-review extension is documented as adding `/code-review` and `/pr-code-review`. [code-review](https://github.com/gemini-cli-extensions/code-review)
- **Cline and opencode:** Cline's GitHub Actions sample is documented as reading `gh pr diff` and posting one free-form comment, and opencode as letting a command template insert `git diff` output. [Cline sample](https://docs.cline.bot/cli/samples/github-pr-review), [opencode commands](https://opencode.ai/docs/commands)
- **PR-Agent (open source):** Documented as fitting a large pull request into one prompt and skipping patches that do not fit, where this page reviews every chunk. [Compression strategy](https://github.com/qodo-ai/pr-agent/blob/main/docs/docs/core-abilities/compression_strategy.md)
