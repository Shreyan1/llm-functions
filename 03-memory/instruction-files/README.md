# instruction-files

`instruction-files` gathers the AGENTS.md files from the project root down to the working folder into one text, so an agent starts with project rules.

Known as: `AGENTS.md` (Codex CLI, opencode and others), `CLAUDE.md` (Claude Code), `GEMINI.md` (Gemini CLI), project instructions, project docs, memory files, context files.

## What it does

Teams write a project's rules once, in a Markdown file such as `AGENTS.md`, and the agent adds it to the system prompt. `instruction-files` finds those files and joins them in a fixed order, ==user file first, then the project root, then each folder down to the working folder==, so the most specific rules come last.

It returns the merged text, the files used, and each file skipped with the reason. No model is called. For example, run from `packages/api`:

```
files used   /home/me/.codex/AGENTS.md, AGENTS.md, docs/style.md, packages/api/AGENTS.md
skipped      packages/api/CLAUDE.md   shadowed by packages/api/AGENTS.md
             /home/me/secrets.md      outside the allowed folders
text         Instructions from AGENTS.md: ... Instructions from packages/api/AGENTS.md: ...
```

## The problem

Reading one file at the root is easy, but it fails quietly in real projects.

- **Monorepos:** An agent started in a package never sees that package's own rules.
- **Several names:** A repository with `AGENTS.md`, `CLAUDE.md` and `GEMINI.md` holding the same rules sends them three times if all load.
- **Includes:** A file that pulls in another with `@docs/style.md` can loop back on itself, or reach a private file through a link or `../`.
- **Size:** A long file can fill much of a small model's window before the conversation starts.

## Flowchart

The whole function at a glance. One loop walks the candidate files in order, and each problem with a file becomes a line in the report rather than an error.

```flowchart
start: INSTRUCTION-FILES(cwd, root, names, ...)
if: Bad names, limits or folders? | yes: end: Error
step: List user files, then each folder from root to cwd
loop:
if: Another candidate file? | no: exit
if: Its folder already has a file? | yes: step: Report it as shadowed | again
step: Check allowed folder, not seen, fits, UTF-8, not empty
if: A check failed? | yes: step: Report the file and the reason | again
step: Add its text under a header and count its size
step: Put its @path lines next in line, one level deeper
again:
end: Return merged text, files used, files skipped
```

## Algorithm

The same path in words. Steps 1 and 2 decide where to look, steps 3 to 5 decide what to load, and step 6 follows includes.

1. **Check:** Empty `names`, a size cap below 1, a negative depth, a missing folder or a working folder outside the root is an error, because each would quietly load nothing. {lines 1-2}
2. **List:** The user files form the first group of candidates. Each folder from the root down to the working folder forms one more group, one path per name. {lines 3-5}
3. **One per folder:** In each group the first file that loads, or that an earlier file already included, is used, and later ones are reported as shadowed. The same file reached through a link is skipped quietly. {lines 7-13}
4. **Check the file:** After links are resolved, a file is skipped with a reason if it is missing, outside the allowed folders, already loaded, too deep, not a file, over the budget, not UTF-8 or empty. {lines 6, 15-24}
5. **Add:** The file's label and text join the result and its size comes off the budget. The folder of the user file becomes an allowed folder. {lines 14, 25-27}
6. **Include:** Each line holding only `@path`, outside fenced code, names a file relative to the current one. Those files are loaded next, one level deeper, and the line itself stays. {lines 28-30}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
INSTRUCTION-FILES(cwd, root, names, user_files, allow, max_bytes, max_depth)
 1  if names is empty or has "" or max_bytes < 1 or max_depth < 0 then error
 2  if root or cwd is not a folder or cwd is not inside root then error
 3  groups ← [user_files]
 4  for each folder f from root down to cwd do
 5      groups ← groups + [[f/n for each n in names]]
 6  allowed ← [root] + allow;  left ← max_bytes;  seen ← {}
 7  for each group in groups do
 8      used ← none
 9      for each path in group that exists do
10          r ← REAL(path)
11          if used ≠ none and r ∈ seen then skip it    ▷ a link to a loaded file
12          else if used ≠ none then report (LABEL(r), "shadowed by " + used)
13          else if LOAD-TREE(path, group is the first) then used ← LABEL(r)
14  return TEXT(files), files, skipped

LOAD-TREE(top, trusted)
15  queue ← [(top, 0)]
16  while queue is not empty do
17      (path, depth) ← remove the first item of queue;  real ← REAL(path)
18      reason ← the first that holds: missing, outside allowed (unless trusted
19          and depth = 0), real ∈ seen, depth > max_depth, not a file,
20          size > left, not UTF-8, empty
21      if reason ≠ none then
22          report (LABEL(real), reason)
23          if depth = 0 then return reason = "already included"
24          continue with the next item
25      seen ← seen + {real};  left ← left − size
26      if trusted and depth = 0 then allowed ← allowed + [folder of real]
27      files ← files + [(LABEL(real), text without outer whitespace)]
28      for each line "@p" in text, outside fences, with no spaces, in order do
29          put (folder of real / p, depth + 1) at the front of queue,
30              after the ones already put there from this file
31  return true
```

`TEXT` writes each file as `Instructions from <path>:`, a blank line and its text, with a blank line between files. `LABEL` gives a path relative to the root when the file is inside it and an absolute path otherwise. `REAL` resolves links for a file that exists and only tidies `..` for one that does not, so a missing include can still be named.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **One file per folder, or every name that matches?** One per folder, the first name in `names` that loads. Many projects keep `CLAUDE.md` as a copy of `AGENTS.md` or a link to it, so loading every match would repeat the rules.
- **Who finds the project root and the user file?** The caller, because projects mark their root differently and each tool keeps its user file somewhere else. The function then reads no environment variables.
- **Includes in place, or as their own blocks?** ==Each included file is its own block==, straight after the file that names it, and the `@path` line stays. Every file gets a header and the code stays a plain queue.
- **What counts as an include?** Only a line holding `@path` and nothing else, outside fenced code. An email address or an `@team` mention never loads a file, but paths with spaces cannot be included.
- **What happens at the size cap?** A file that does not fit is skipped whole and reported, and later files that fit still load, because half a file would look complete to the model.
- **Where may files come from?** The root, the user file's folder and any folder in `allow`. Links and `..` are resolved before the check, so a committed link cannot pull a private file into the prompt.
- **Errors or reports?** Bad arguments raise, but a problem with one file only goes into `skipped`, so one broken include cannot stop the agent starting.

## Use it

Call it once when a session starts, put the text into the system prompt, and show the skipped list to the user so a missing rule is noticed.

```python
import os
from instruction_files import instruction_files

root = "/home/me/repo"                    # for example the folder that holds .git
home = os.path.expanduser("~")
found = instruction_files(os.getcwd(), root, names=("AGENTS.md", "CLAUDE.md"),
                          user_files=(home + "/.codex/AGENTS.md",))
for item in found["skipped"]:
    print("not loaded:", item["path"], "-", item["reason"])
system = "You are a coding assistant.\n\n" + found["text"]
```

## Code

The same function in three languages. Each file is complete on its own and gives the same text and the same report for the same folders.

{{code}}

## On local models

This function never calls a model, but its text goes into every request, so small models shaped it.

- **A small context window:** The default cap of 16,384 bytes is about 4,000 tokens, a quarter of a 16,000-token window. Lower it for smaller windows.
- **Rules for the wrong folder:** Each file starts with `Instructions from <path>:`, so a model can tell that a rule belongs to `packages/web` and not to its own package.
- **Conflicting rules:** Small models weigh contradictions poorly. The most specific file comes last, but short files without overlap work better.
- **Mentions taken as includes:** The whole-line rule (pseudocode line 28) keeps an email address from pulling a file into the prompt.

## How it was tested

{{verified}}

## In real tools

Five sources that describe the same job, and what each documents differently. Nothing here is copied from them.

- **AGENTS.md:** Documented as one file at the repository root plus one per subproject, where the closest file to the edited file wins. [agents.md](https://agents.md/)
- **Codex CLI:** Documented as reading a user file, then one file per folder from the project root to the working folder, skipping empty files and stopping at 32 KiB by default. [AGENTS.md](https://learn.chatgpt.com/docs/agent-configuration/agents-md)
- **Claude Code:** Documented as loading `CLAUDE.md` from the working folder and every folder above it, root first, and `AGENTS.md` when there is no `CLAUDE.md`. `@path` imports go four hops deep, and imports outside the project need approval. [Memory](https://code.claude.com/docs/en/memory)
- **Gemini CLI:** Documented as joining a global `GEMINI.md` with workspace files and their parents. `context.fileName` sets other names, and `@file.md` imports go five levels deep by default. [GEMINI.md](https://geminicli.com/docs/cli/gemini-md/), [Imports](https://geminicli.com/docs/reference/memport/)
- **opencode:** Documented as loading a global `AGENTS.md`, then project files walking up from the workspace, with `CLAUDE.md` read where a folder has no `AGENTS.md`. [Rules](https://opencode.ai/docs/rules/)
