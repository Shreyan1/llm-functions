# skills

`skills` finds SKILL.md skill folders, lists each name and description for the system prompt, and gives the model a tool to load one.

Known as: Agent Skills, `SKILL.md` (agentskills.io, Claude Code, Codex CLI, Gemini CLI, opencode), `activate_skill` (Gemini CLI), `$skill` mentions (Codex CLI), `/skill-name` (Claude Code), progressive disclosure.

## What it does

A skill is a folder of instructions for one kind of task, such as filling in PDF forms. Its `SKILL.md` starts with front matter, a short YAML block giving a `name` and a `description`, followed by the instructions in Markdown. The model sees ==only the names and descriptions at first== and loads a skill's instructions when a task needs them.

`skills` builds that index and the `load_skill` tool, and `load_skill` answers the model's call. No model is called. For example:

```
index    - git-release: Draft release notes and a version tag from the commits since the last tag.
         - pdf-processing: Extract text and tables from PDF files, fill PDF forms and merge PDFs. ...
skipped  ~/.agents/skills/git-release/SKILL.md   name already used by .agents/skills/git-release/SKILL.md
call     load_skill {"name": "pdf-processing"}  ->  <skill name="pdf-processing"> ...instructions... </skill>
```

## The problem

Putting every skill into the system prompt works for two or three, then fails quietly.

- **The window fills up:** Twenty skills of a few thousand tokens fill a small model's window before the user types.
- **Skills written for other tools:** These carry extra fields and loose YAML. Too strict a reader refuses them, and too loose a one loads a name the model cannot use.
- **Clashes and broken files:** A name used twice or a missing description should not stop the agent starting, but someone needs to know.

## Flowchart

The whole of `skills` at a glance. A problem with one skill becomes a line in the report, not an error.

```flowchart
start: SKILLS(folders, max_index_chars, max_skill_bytes)
if: A limit below 1? | yes: end: Error
step: List each folder's subfolders that hold a SKILL.md
loop:
if: Another skill folder? | no: exit
step: Read SKILL.md and its front matter
if: Unreadable, or breaks the spec? | yes: step: Report it with the reason | again
if: Name already found? | yes: step: Report it as a duplicate | again
step: Add the name, description and path
again:
if: Index over max_index_chars? | yes: step: Cut long descriptions, then drop the last skills
end: Return index text, load_skill tool, skills, skipped
```

`load_skill` has early answers of its own, each a reply the model can act on.

```flowchart
start: LOAD_SKILL(skills, arguments)
if: No skills at all? | yes: end: Error
step: Read a name from the arguments, leniently
if: No name given? | yes: end: Reply with an example and the names
step: Tidy case, a leading / $ @, spaces and underscores
if: No skill by that name? | yes: end: Reply with the names
step: Read SKILL.md again
if: Gone, too big or broken now? | yes: end: Reply with the reason
end: Return the instructions in a skill tag
```

## Algorithm

The same path in words. Steps 1 to 3 build the index once per session, and steps 4 to 6 run on each `load_skill` call.

1. **List:** Look in each folder the caller passes, in order, for subfolders holding a `SKILL.md`. Missing folders, hidden ones such as `.git`, and plain files are passed over quietly, because agents look in several places that are usually empty. {lines 3-5}
2. **Read and check:** Read the front matter and check it against the Agent Skills specification. A skill that is unreadable, breaks the rules, or repeats a name is reported with the reason, so the earlier folder wins a clash. {lines 6-12}
3. **Fit the index:** Write one line per skill under a short instruction. Over `max_index_chars`, the longest descriptions are cut to one shared length, and the last skills are dropped only if 40 characters each will not fit. {lines 13-14, 16-27}
4. **Read the call:** Take the name from the call's arguments. An unusable call gets an example and the names in reply. {lines 28-31}
5. **Match:** Tidy the name and look it up. An unknown name gets a reply listing the real ones. {lines 32-33}
6. **Load:** Read `SKILL.md` again and return its instructions without front matter, in a `<skill>` tag naming its folder. {lines 34-36}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
SKILLS(folders, max_index_chars, max_skill_bytes)
 1  if max_index_chars < 1 or max_skill_bytes < 1 then error
 2  found ← [ ];  skipped ← [ ];  owner ← empty map
 3  for each folder f in folders that exists do
 4      for each entry e of f, in name order, not hidden, with e/SKILL.md do
 5          path ← f/e/SKILL.md
 6          fields, body, reason ← READ-SKILL(path, max_skill_bytes)
 7          if reason = none then reason ← CHECK(fields, e)
 8          if reason = none and fields.name ∈ owner then
 9              reason ← "name already used by " + owner[fields.name]
10          if reason ≠ none then append (path, reason) to skipped
11          else owner[fields.name] ← path
12              append (fields.name, fields.description, path) to found
13  text ← FIT-INDEX(found, max_index_chars, skipped)
14  tool ← LOAD-SKILL-TOOL(names in found) if found is not empty else none
15  return text, tool, found, skipped

FIT-INDEX(found, max, skipped)
16  base ← length(INTRO) + Σ (5 + length(s.name)) for s in found
17  need ← base + Σ min(length(s.description), 40) for s in found
18  while found is not empty and need > max do
19      move the last skill of found to skipped, "no room in the index"
20      take that skill's part out of base and need
21  if found is empty then return ""
22  room ← max − base;  limit ← 1024
23  for each description length d, shortest first, counting i from 0 do
24      share ← ⌊room / (length(found) − i)⌋
25      if d > share then limit ← share and leave the loop
26      room ← room − d
27  return INTRO, then "- name: " + CLIP(description, limit) for each skill

LOAD-SKILL(found, arguments, max_skill_bytes)
28  if max_skill_bytes < 1 or found is empty then error
29  a ← arguments parsed as JSON, or arguments as text if that fails
30  if a is an object then a ← a.name or a.skill, whichever is text
31  if a is not text or is blank then return "", HOW(first name) + names
32  key ← a trimmed, without leading / $ @, lower case, " " and "_" made "-"
33  if no skill in found is named key then return "", NOT-FOUND(a) + names
34  fields, body, reason ← READ-SKILL(path of that skill, max_skill_bytes)
35  if reason ≠ none then return "", "could not be loaded: " + reason
36  return name, "<skill name=…>" + folder line + body + "</skill>"
```

`READ-SKILL` refuses a file that is missing, over `max_skill_bytes`, not UTF-8, or without front matter between two `---` lines and text after it. `CHECK` wants a name of 1 to 64 lowercase letters, digits and single hyphens matching its folder, a description of 1 to 1,024 characters, and no `disable-model-invocation: true`.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Strict or lenient about the name?** Strict. The agentskills.io guide suggests loading a name that does not match its folder with a warning. Here it is skipped, because the name is what the model types, and `skipped` says what to fix.
- **A real YAML parser?** No, because the files use only the standard library. The reader handles `key: value` lines, quoted strings, block scalars and continued lines. Unknown fields such as `allowed-tools` are ignored, so skills written for Claude Code still load.
- **Which folder wins a clash?** The one listed first. Pass project folders before the user's, as the integration guide recommends.
- **What happens at the size cap?** ==Long descriptions are cut to one shared length==, so short ones stay whole and no skill loses all its keywords. Only then are skills dropped, from the end, and reported.
- **Read the instructions at the start or when loaded?** When loaded, so edits made during a session count and a deleted skill gives a reply instead of stale text.
- **Errors or replies?** Bad limits raise an error and a bad skill goes into `skipped`. A bad tool call gets a reply naming the skills, because the model can try again.
- **List the skill's other files?** No. The reply names the skill's folder, and the model reads files such as `scripts/extract.py` with its own tools.

## Use it

Build the index when a session starts, show the skipped list to the user, and answer each `load_skill` call with the handler.

```python
import os
from skills import skills, load_skill

home = os.path.expanduser("~")
found = skills([".agents/skills", home + "/.agents/skills"])   # project first, so it wins a clash
for item in found["skipped"]:
    print("skill not loaded:", item["path"], "-", item["reason"])
system = "You are a coding assistant.\n\n" + found["text"]
tools = [found["tool"]] if found["tool"] else []
# ... in the agent loop, when the model calls load_skill:
result = load_skill(found["skills"], call["function"]["arguments"])
messages.append({"role": "tool", "tool_call_id": call["id"], "content": result["content"]})
```

## Code

The same functions in three languages. Each file is complete on its own and gives the same index, report and replies.

{{code}}

## On local models

No model is called here, but the model reads the index and calls the tool, so small models shaped both.

- **Names typed loosely:** `PDF_Processing`, `/pdf-processing` and `pdf processing` all load `pdf-processing` (pseudocode line 32).
- **Arguments in the wrong shape:** A bare JSON string, plain text, or `skill` in place of `name` are read (pseudocode lines 29 and 30). Anything else gets an example call in reply.
- **Made-up names:** The tool's `name` parameter lists the real names as an `enum`, and an unknown name gets the list in reply.
- **A small context window:** The default index cap of 4,000 characters is about 1,000 tokens, and the skill cap of 20,000 bytes about 5,000, the size the specification recommends.
- **Instructions lost in a long session:** The `<skill name="...">` wrapper lets a compaction step find loaded instructions and keep them.

## How it was tested

{{verified}}

## In real tools

Six sources on the same job. Nothing here is copied from them.

- **Agent Skills specification:** Documented as a folder with a `SKILL.md` whose `name` (1 to 64 characters, matching the folder) and `description` (1 to 1,024) are required, with the body loaded on activation. [Specification](https://agentskills.io/specification)
- **Agent Skills integration guide:** Documented as recommending lenient checks, project skills over user skills, and a tool with the names as an enum. [Adding skills support](https://agentskills.io/integrate-skills)
- **Claude Code:** Documented as reading `.claude/skills/<name>/SKILL.md` with every field optional. The listing caps each entry at 1,536 characters within 1% of the context window. [Skills](https://code.claude.com/docs/en/skills)
- **Codex CLI:** Documented as scanning `.agents/skills` from the working folder up to the repository root, then user and bundled skills, in a list capped at 2% of the context window that shortens descriptions first. [Skills](https://learn.chatgpt.com/docs/build-skills)
- **Gemini CLI:** Documented as putting names and descriptions in the system prompt and loading a skill with `activate_skill` after asking the user. [Agent Skills](https://geminicli.com/docs/cli/skills/), [activate_skill](https://geminicli.com/docs/tools/activate-skill)
- **opencode:** Documented as loading a skill by id with a `skill` tool that returns the body, its folder and up to ten file paths. [Skills](https://opencode.ai/docs/skills/)
