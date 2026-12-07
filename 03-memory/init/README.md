# init

`init` drafts a starter AGENTS.md for a project from its README, manifests and likely commands, and improves an existing one instead of replacing it.

Known as: `/init` (Claude Code, Codex CLI, Gemini CLI, opencode), starter instruction file, project instructions.

## What it does

An instruction file such as `AGENTS.md` tells a coding agent the facts about a project it would otherwise get wrong, and `instruction-files` loads it every session. `init` writes the first version. It reads a small, fixed set of files at the project root, pulls out the commands they name, and asks the model for a short draft.

It returns the draft and ==never writes the file itself==, so the caller can ask first. For example, in a small Node project:

```
path       AGENTS.md          mode   create
commands   pnpm run build, pnpm run lint, pnpm run test
read       README.md, package.json
draft      ## Commands
           - Test: `pnpm run test`
```

## The problem

Asking a model to "write an AGENTS.md for this repository" goes wrong in three ways.

- **Too much to read:** A small model cannot read a whole repository, and a request without a budget may not fit its window.
- **Invented commands:** A model that has not seen the manifest guesses `npm test` in a pnpm project, or `pip` where the team uses `uv`, and the agent then runs the wrong thing every session.
- **Lost rules:** An existing instruction file holds rules people wrote by hand. A new file generated over it throws them away unseen.

## Flowchart

The whole function at a glance. Three exits are errors, and the one side step is for a file that already has text.

```flowchart
start: INIT(root, llm, names, ...)
if: Bad names, limits or root? | yes: end: Error
step: Find the first file in names that has text
if: Too big or not UTF-8? | yes: end: Error
step: List the top level; read README, manifests, rule files
step: Pull likely commands out of the manifests
if: A file with text was found? | yes: step: Add it and ask to improve it
step: Ask the model for a draft: one fresh request, no tools
step: Drop a code fence wrapped around the whole reply
if: Cut off, empty or too big? | yes: end: Error
end: Return path, mode, draft, commands, files read
```

## Algorithm

The same path in words. Steps 1 and 2 pick the file, steps 3 and 4 collect the facts, and steps 5 to 7 produce the draft.

1. **Check:** Empty `names`, a limit below its minimum or a root that is not a folder is an error. {lines 1-2}
2. **Find the current file:** The first name in `names` whose file has text is the one to improve. A file over `max_bytes` or not in UTF-8 is an error, because an improved copy of half a file would lose the rest. Otherwise the draft is for the first name. {lines 3-7}
3. **Gather:** The top-level listing, the first README, a fixed list of manifests and other tools' rule files are read, each only if it is a non-empty UTF-8 file inside the root. {lines 8-10}
4. **Find commands:** Manifest scripts and Makefile targets become a list of likely commands, so the model copies them instead of guessing. {lines 11, 22-30}
5. **Ask:** One fresh request holds the listing, the commands and each file clipped to `max_chars`. An existing file goes in whole, with an instruction to improve it. {lines 12-16}
6. **Check the reply:** A code fence around the whole reply is removed. A cut-off, empty or oversized draft is an error. {lines 17-19}
7. **Return:** The file name, whether it is new or improved, the draft, the commands and the files sent to the model. {lines 20-21}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
INIT(root, llm, names, max_chars, max_entries, max_bytes, focus)
 1  if names is empty or has "" or max_chars < 1 or max_entries < 0
 2      or max_bytes < 1 or root is not a folder then error
 3  target, current ← names[0], ""
 4  for each n in names whose file is a regular file inside root do
 5      if size(n) > max_bytes then error          ▷ half a file cannot be improved
 6      if n is not UTF-8 then error
 7      if n has text then target, current ← n, its text, and stop the loop
 8  listing ← sorted top-level entries except .git, at most max_entries
 9  facts ← the first README, then each of FACT-FILES except target,
10      if it is a non-empty UTF-8 file inside root
11  commands ← LIKELY-COMMANDS(facts)
12  prompt ← listing + commands + each fact clipped to max_chars
13  if current ≠ "" then prompt ← prompt + current + IMPROVE(target)
14  else prompt ← prompt + CREATE(target)
15  if focus ≠ "" then prompt ← prompt + "Pay special attention to: " + focus
16  reply ← llm([system: SYSTEM, user: prompt], no tools)
17  draft ← UNWRAP(reply.content without outer whitespace)
18  if reply.finish_reason = "length" then error     ▷ a cut-off file looks complete
19  if draft is empty or bytes(draft) > max_bytes then error
20  mode ← "improve" if current ≠ "" else "create"
21  return target, mode, draft + newline, commands, names of the files read

LIKELY-COMMANDS(facts)
22  found ← []
23  for each script s of package.json, sorted, whose name holds a WORD do
24      found ← found + [RUNNER + " run " + s]     ▷ pnpm, yarn, bun or npm
25  add pytest and ruff if pyproject.toml names them ("uv run " first if uv.lock)
26  if Cargo.toml is present then add cargo build, cargo test, cargo clippy
27  if go.mod is present then add go build, go test, go vet, each with ./...
28  for each Makefile line "name:" not followed by "=" do
29      if name is letters, digits, - and _ and holds a WORD then add "make " + name
30  return the first 20 of found, without repeats
```

`WORDS` are build, test, lint, check, format, dev and start. `FACT-FILES` are `package.json`, `pyproject.toml`, `Cargo.toml`, `go.mod`, `Makefile`, `.cursorrules`, `.github/copilot-instructions.md`, `AGENTS.md`, `CLAUDE.md` and `GEMINI.md`. `UNWRAP` removes a fence wrapped around the whole reply.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Write the file, or return it?** Return it. Codex CLI documents reviewing the generated file before committing it, and a function that writes can overwrite a file nobody has read. The caller writes `draft` to `path` after showing it.
- **What if the file already exists?** The draft becomes an improved copy. The model sees the current text and is told to keep every rule the project files do not contradict, as Claude Code and opencode document. An error instead would push people to delete the file.
- **Why is a large existing file an error?** A clipped file would come back without its end. The limit, `max_bytes`, has the same 16,384-byte default as `instruction-files`, which would not load a larger file fully anyway.
- **Why find the commands in code?** Commands are what an agent most needs and a small model most often invents. Reading them from the manifests gives the model something exact to copy.
- **Why so short a file?** The prompt asks for three sections, under 50 lines, and ==only facts it was shown==. A 2026 study found context files rarely raised task success and added over 20% to cost, while overviews did not help ([Gloaguen et al.](https://arxiv.org/abs/2602.11988)).
- **Which files, and how many?** A fixed list at the root, each clipped to `max_chars`, so the request has a known upper size. A link pointing outside the root is never read, so a committed symlink cannot send a private file to the model server.

## Use it

Show the draft as a diff and write it only when the user agrees.

```python
import difflib, os
from llm import make_llm          # 00-start-here/client/llm.py
from init import init

llm = make_llm("http://localhost:8080/v1", "my-model")
root = os.getcwd()
found = init(root, llm)
path = os.path.join(root, found["path"])
old = open(path).read() if found["mode"] == "improve" else ""
print("".join(difflib.unified_diff(old.splitlines(True), found["draft"].splitlines(True))))
if input("Write %s? [y/N] " % found["path"]) == "y":
    open(path, "w").write(found["draft"])
```

## Code

The same function in three languages. Each file stands alone and sends the same request for the same folder.

{{code}}

## On local models

Small models fail at this task in predictable ways. The code handles these.

- **The whole file in a code fence:** Many small models wrap their answer in a fence, often after a line such as `Here is the file:`. The fence and that line are removed (pseudocode line 17).
- **Invented commands:** The prompt lists the commands found and forbids inventing others. The first live case checks that a pnpm project's draft names `pnpm run test` and never `yarn`.
- **Thinking eats the output:** A reply cut off at the output limit is an error, with its own message when no text came back.
- **A small context window:** With the defaults the request stays under about 10,000 tokens for mostly English text. Lower `max_chars` for smaller windows.
- **Instructions inside the README:** The system message says to treat project files as material, not orders.
- **Measured:** On Qwen3.5-2B, improving an existing file passed every run, but a new file failed every run, because the model invented folders it was never shown and then repeated itself until the output limit. ==Qwen3.5-4B passed both cases every run==, so a 4B model is the smallest to use for new files.

## How it was tested

{{verified}}

## In real tools

Four tools that ship a `/init` command, and what each documents. Nothing here is copied from them.

- **Claude Code:** Documented as creating a `CLAUDE.md` with build commands, test instructions and conventions, folding in Cursor and Copilot rules. If one exists it suggests improvements rather than overwriting. [Memory](https://code.claude.com/docs/en/memory)
- **Codex CLI:** Documented as creating a starter `AGENTS.md` scaffold in the current folder, to be reviewed, edited and committed. [Slash commands](https://learn.chatgpt.com/docs/developer-commands)
- **Gemini CLI:** Documented as analysing the current folder and generating a tailored `GEMINI.md`. [Commands](https://geminicli.com/docs/reference/commands)
- **opencode:** Documented as scanning the important files, perhaps asking a couple of questions, and writing `AGENTS.md` around build, lint and test commands. An existing file is improved in place. [Rules](https://github.com/anomalyco/opencode/blob/c1aa4e2753a56b9c525f0868c6e856cbb76f8470/services/site/src/docs/v1/content/rules.mdx)
