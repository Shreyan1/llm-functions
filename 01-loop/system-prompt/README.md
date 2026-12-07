# system-prompt

`system-prompt` builds an agent's system prompt from its role, tools, instruction files and environment, in a fixed order, trimmed to a token budget.

Known as: system prompt assembly, context files (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`), environment context.

## What it does

The system prompt is the first message of every request an agent sends. It tells the model who it is, what it can do and where it is working. `system-prompt` puts it together from parts you pass in, and reads no files and calls no model itself.

The parts always come out in the same order, with the ones that change least first:

```
You are a coding assistant. ...           the role, never trimmed
# Tools                                   one line per tool
# Instructions from ~/.agents/AGENTS.md   each instruction file, in the order given
# Instructions from AGENTS.md
# Environment                             working folder, operating system, date
# Git status                              last, because it changes most often
```

It returns the prompt, its estimated size in tokens and a list of ==what it trimmed to fit==, such as `{"part": "Git status", "action": "clipped", "removed_tokens": 10}`. The inputs are never changed.

## The problem

Joining strings works until the session gets long or the project gets big. Then three things go wrong:

- **The prompt is reprocessed every turn:** Servers reuse the cached start of a prompt only while it is byte for byte the same. A date or git status near the top makes everything after it new.
- **It does not fit:** A large instruction file or a long git status can fill much of a small context window before the user types anything.
- **Things vanish silently:** If parts are cut without a record, nobody knows the model never saw a rule from `AGENTS.md`.

## Flowchart

The whole function at a glance. The loop removes one part per pass, lowest priority first, until the prompt fits.

```flowchart
start: BUILD-SYSTEM-PROMPT(parts, budget)
if: Bad budget, role or part? | yes: end: Error
step: Render tools, files, environment and git status
if: Role alone over budget? | yes: end: Error
loop:
if: Over budget? | no: exit
step: Take the lowest-priority part left
if: Some whole lines fit? | yes: step: Keep them and add a cut marker | again
step: Drop the part
again:
end: Return prompt, token count and what was trimmed
```

## Algorithm

The same path in words. Steps 1 and 2 prepare the parts, steps 3 to 5 fit them to the budget, and step 6 joins them.

1. **Check:** A budget below 1 or a blank role is an error, because no prompt could be right. {lines 1-2}
2. **Render:** Turn each part into a section with a heading, leaving out empty ones. An unknown environment key is an error, because a misspelt key would otherwise vanish unnoticed. So are nameless tools and files without a path. {lines 1-11}
3. **Measure:** Count everything in UTF-8 bytes, where the budget allows four bytes per token. If the role alone is over, stop with an error, because the role is never trimmed. {lines 4-6}
4. **Trim:** Visit the sections lowest priority first, that is git status, tools, instruction files in the order given, then environment. Stop as soon as the prompt fits. {lines 7-9, 14-16}
5. **Clip:** The section that crosses the limit keeps as many whole lines as fit, followed by a marker that says it was cut. If not one line fits, the section is dropped. {lines 10-13}
6. **Join:** Put the role and the remaining sections together in their fixed order, with a blank line between each. {lines 17-18}

## Pseudocode

The exact version. The rest of the page refers to these line numbers. Step 2 refers to the first block, and the other steps refer to BUILD-SYSTEM-PROMPT.

```pseudocode
RENDER(env, tools, instructions)
 1  if env has a key other than cwd, os, date, git then error
 2  if an env value is not text then error
 3  if a tool has no name then error
 4  lines ← "- name: first line of its description" for each tool
 5  sections ← [(1, "# Tools", lines)] if there are tools, else [ ]
 6  for each file in instructions do
 7      if file has no path or no text then error
 8      if file.text is not blank then add (2, "# Instructions from " + path, text)
 9  if cwd, os or date is set then add (3, "# Environment", one line for each)
10  if git is not blank then add (0, "# Git status", git)   ▷ changes most often
11  return sections                                      ▷ (rank, heading, body)
```

```pseudocode
BUILD-SYSTEM-PROMPT(role, env, tools, instructions, budget)
 1  if budget < 1 then error
 2  if role is blank then error
 3  sections ← RENDER(env, tools, instructions)
 4  room ← 4 × budget                          ▷ ceil(bytes / 4) ≤ budget
 5  if bytes(role) > room then error           ▷ the role is never trimmed
 6  total ← bytes(role) + Σ (bytes(s) + 2) over s in sections
 7  trimmed ← [ ]
 8  for each s in sections, lowest rank first do
 9      if total ≤ room then break
10      space ← room − (total − bytes(s)) − bytes(s.heading) − 2 − bytes(MARKER)
11      body ← the whole lines at the start of s.body that fit in space bytes
12      if body is blank then action ← "dropped"; new ← ""
13      else action ← "clipped"; new ← body + MARKER
14      trimmed ← trimmed + [(s.heading, action, tokens removed)]
15      total ← total − (bytes(s) + 2) + (bytes(new section) + 2, or 0 if dropped)
16      s.body ← new
17  prompt ← role and each section with a body, in prompt order, blank lines between
18  return (prompt, ceil(bytes(prompt) / 4), trimmed)
```

Two notes:

- `bytes(s)` is the UTF-8 size of the heading, a blank line and the body. The `+ 2` is the blank line before each section.
- Ranks give the trim order (git 0, tools 1, files 2, environment 3). The sort is stable, so instruction files are trimmed in the order they were given.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Which order?** Stable parts first and changing parts last. Anthropic's API docs say ==a change at one level invalidates that level and everything after it== ([prompt caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching)), and OpenAI's guide says to put stable content first ([prompt caching](https://developers.openai.com/api/docs/guides/prompt-caching)). So the git status goes last.
- **Why not the caller's key order for the environment?** A fixed order means the same facts always give the same bytes.
- **What is trimmed first?** The git status, because it changes most and the model can run `git status` itself. Then the tool list, because the full definitions go with the request anyway. Then instruction files, first given first, since Codex CLI and Claude Code are documented as reading the more specific files after the broader ones. The environment goes last, and the role never.
- **Clip or drop?** The part that crosses the limit keeps whole lines and gains a marker. Half a line is never kept, because "Use tabs only in Makefiles" cut to "Use tabs" says the opposite.
- **Bytes or characters?** Bytes, four to a token, the same estimate as `token-count`. Comparing `bytes ≤ 4 × budget` is exact, so no rounding can push the result over.
- **Why report what was trimmed?** So your program can warn the user that a rule from their `AGENTS.md` never reached the model.

## Use it

Gather the parts once at the start of a session, build the prompt, and keep it for the whole session.

```python
from system_prompt import build_system_prompt

tools = []                                         # your OpenAI tool definitions
env = {"cwd": "/home/ana/app", "os": "linux", "date": "2026-12-07",
       "git": "On branch main\nM src/app.py"}       # gathered once, at session start
rules = [{"path": "AGENTS.md", "text": open("AGENTS.md").read()}]
out = build_system_prompt("You are a coding assistant.", env, tools, rules, 2000)
for t in out["trimmed"]:
    print("system prompt: %s %s, %d tokens" % (t["part"], t["action"], t["removed_tokens"]))
messages = [{"role": "system", "content": out["prompt"]}]
```

## Code

The same function in three languages. Each file is complete on its own, so copy one and call it.

{{code}}

## On local models

Small models on your own machine change what matters here.

- **Reading the prompt is slow:** On a laptop, reading a long prompt can take seconds. The llama.cpp [server](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) is documented as reusing the common prefix of consecutive requests, so a system prompt that stays the same is processed once. Build it once per session, not once per turn.
- **The window is small:** With a 16,000-token window, a budget of about 2,000 leaves room for the conversation. `trimmed` says which parts did not fit.
- **Long tool descriptions:** Only the first line of each description goes into the list. The full definitions still go with the request.

## How it was tested

{{verified}}

## In real tools

How four tools document the same job. Nothing here is copied from them.

- **Claude Code:** CLAUDE.md files are documented as joined from the root down to the working folder and sent as a user message after the system prompt, with a target of under 200 lines each. Here the files go inside the system message. [Memory](https://code.claude.com/docs/en/memory)
- **Codex CLI:** AGENTS.md files are documented as joined from the project root down with blank lines, skipping empty files, and it stops adding files once their combined size reaches `project_doc_max_bytes` (32 KiB by default). Here the most specific file is kept longest instead. [AGENTS.md](https://learn.chatgpt.com/docs/agent-configuration/agents-md)
- **opencode:** The global AGENTS.md is documented as loaded first, then the project's, combined without resolving conflicts between them. [Rules](https://opencode.ai/docs/rules/)
- **Aider:** Its repository map is documented as fitted to a token budget (`--map-tokens`, 1k by default) by keeping the most referenced names. [Repository map](https://aider.chat/docs/repomap.html)
