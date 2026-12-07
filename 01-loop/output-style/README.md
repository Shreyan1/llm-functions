# output-style

`output-style` turns a user's choice of reply style, built-in or from a Markdown file, into the style section of an agent's system prompt.

Known as: `/output-style` and `outputStyle` (Claude Code), `personality` (Codex CLI), response style, reply tone.

## What it does

An output style is a few rules for how the agent writes its replies, such as their length and what they include. It changes ==only how the agent writes==, not what it may do. None of the three functions calls a model or changes its input.

- `output_style(choice)` takes a built-in name (`default`, `concise`, `explanatory`) or the path of a style file, and returns its name, description and section.
- `list_styles(folder)` returns the built-ins, then each valid `*.md` file in the folder, and the files it skipped with a reason.
- `switch_style(prompt, current, choice)` swaps the section in a system prompt and says whether the prompt changed.

A style file is Markdown with a short header between two `---` lines:

```
---
name: Reviewer
description: Lists problems by severity, blocking first.
---
List each problem as one line: severity, file:line, what is wrong.
```

## The problem

People want different replies from the same agent. Without a setting, three things go wrong:

- **The request does not last:** "Keep it short" typed once is an ordinary message. A long session summarises it away, and the replies drift back.
- **The safety rules go with the tone:** Rewriting the system prompt to change the tone can drop the rules about tools and dangerous commands.
- **A broken file fails quietly:** A style file with a misspelt key loads with half its settings, and nobody can tell why.

## Flowchart

The main function at a glance. Every exit on the right but the second is an error naming the problem.

```flowchart
start: OUTPUT-STYLE(choice, max_bytes)
if: Bad limit or blank choice? | yes: end: Error
if: A built-in name? | yes: end: Return its fixed section
if: Nothing at that path? | yes: end: Error listing the built-in names
if: Not a file, too big or not UTF-8? | yes: end: Error naming the problem
step: Split off the front matter between two --- lines
if: Bad line, unknown key or missing field? | yes: end: Error naming the line or field
if: Nothing after the front matter? | yes: end: Error
end: Return name, description and heading + body
```

## Algorithm

The same path in words. Steps 1 to 5 are `output_style`, step 6 is `list_styles` and step 7 is `switch_style`.

1. **Check:** A size limit below 1 or a blank choice is an error. {line 1}
2. **Built-in first:** A built-in name, in any letter case, returns its fixed text. A file never shadows it, so `concise` always means the same thing. {lines 2-3}
3. **Read the file:** Anything else is a path, and nothing there is an error listing the built-ins. The file must be no larger than `max_bytes`, checked before reading, and UTF-8. {lines 4-5, 7-9}
4. **Parse the front matter:** Each line between the two `---` lines must be `key: value`, with the key `name` or `description`, given once. {lines 10-16}
5. **Check and return:** The name and description must be present and short, the name must not be a built-in one, and the text after the front matter becomes the section. {lines 6, 17-21}
6. **List:** Read each visible `*.md` file in name order, one level deep. A bad file, or a name already taken, is skipped with its reason. {lines 22-30}
7. **Switch:** Replace the current section, which must appear exactly once, and report `changed`, because a changed prompt costs a cache miss. {lines 31-35}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
OUTPUT-STYLE(choice, max_bytes)
 1  if max_bytes < 1 or choice is blank then error
 2  for each (name, description, text) in BUILT-IN do
 3      if lower(trim(choice)) = name then return name, description, "", HEAD + text
 4  if nothing exists at path choice then error      ▷ the message lists built-ins
 5  style, reason ← READ-STYLE(choice, max_bytes)
 6  if reason ≠ none then error choice + ": " + reason else return style

READ-STYLE(path, max_bytes)                          ▷ a style, or why not
 7  if path is not a file then return "not a file"
 8  if size(path) > max_bytes then return "over the limit"   ▷ before reading
 9  lines ← the file as UTF-8 less a BOM, split, CR removed, or "not UTF-8 text"
10  if lines[0] ≠ "---" then return "no front matter"
11  e ← index of the next "---" line, or return "not closed" if there is none
12  for each line in lines[1..e) that is not blank or a # comment do
13      if line is indented or has no key before a colon then return "bad line"
14      if key ∉ {name, description} then return "unknown key"
15      if key was given before then return "given twice"
16      fields[key] ← value trimmed, less one pair of quotes around it
17  if name is empty, over 64 characters or a built-in name then return why
18  if description is empty or over 200 characters then return why
19  body ← the lines after e, joined and trimmed
20  if body is empty then return "no instructions after the front matter"
21  return name, description, path, HEAD + body

LIST-STYLES(folder, max_bytes)
22  if max_bytes < 1 then error
23  styles ← the built-ins;  skipped ← [ ];  owner ← empty map
24  if folder is not a folder then return styles, skipped
25  for each entry e of folder, in name order, not hidden, ending in ".md" do
26      style, reason ← READ-STYLE(folder/e, max_bytes)
27      if reason = none and lower(style.name) ∈ owner then reason ← "already used"
28      if reason ≠ none then append (folder/e, reason) to skipped
29      else owner[lower(style.name)] ← folder/e;  append style to styles
30  return styles, skipped

SWITCH-STYLE(prompt, current, choice, max_bytes)
31  n ← number of times current occurs in prompt, 0 if current is empty
32  if n ≠ 1 then error                              ▷ the swap must hit one place
33  style ← OUTPUT-STYLE(choice, max_bytes)
34  new ← prompt with current replaced by style.section
35  return style, new, new ≠ prompt                  ▷ changed means a cache miss
```

`HEAD` is the heading `# How to write your replies` and a line saying every rule above still applies.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Does a style replace the default writing rules or add to them?** It replaces them, so the prompt holds exactly one style section and `default` is a style like the others. Two sets of writing rules, such as "give the detail" and "keep it short", contradict each other. Claude Code's built-in styles are documented as adding to its default instructions instead.
- **What can a style never remove?** The rules that keep the agent safe, such as asking before deleting files and how to call tools. They live in your core text above the section, which nothing here touches.
- **Where does the section go?** After the core text, inside the role you pass to `build_system_prompt` from `01-loop/system-prompt`. The role is never trimmed and stays the same all session.
- **What about switching mid-session?** A new system prompt changes the start of every request, so ==the prompt cache misses once== and the whole conversation is read again (see `cache-friendly-prefix`). Apply a new choice from the next session, or switch at a natural break and accept one slow turn. Claude Code is documented as sending a new style as a message, which keeps the cache, but compaction can summarise a message away.
- **Why so strict about the file?** A misspelt key such as `descripton` is an error naming its line, because ignoring it would look like a missing description later. Without a YAML library, the format is plain `key: value` lines.
- **Why can no file take a built-in name?** So a name always means one style.
- **Why a size limit?** The section goes into every request. The default of 4,000 bytes is about 1,000 tokens.

## Use it

List the styles for a picker, build the prompt once per session, and switch only if the user accepts the cost.

```python
from output_style import list_styles, output_style, switch_style
from system_prompt import build_system_prompt        # 01-loop/system-prompt

CORE = "You are a coding assistant. Ask before deleting files. Call tools with valid JSON."
for s in list_styles(".agents/output-styles")["styles"]:
    print(s["name"], "-", s["description"])
style = output_style("concise")                       # or a path from the list
out = build_system_prompt(CORE + "\n\n" + style["section"], {}, [], [], 2000)
messages = [{"role": "system", "content": out["prompt"]}]
# Later, if the user accepts one slow, uncached turn:
new = switch_style(messages[0]["content"], style["section"], "explanatory")
messages[0] = {"role": "system", "content": new["prompt"]}
```

## Code

The same functions in three languages. Each file is complete on its own, so copy one and call it.

{{code}}

## On local models

Small models on your own machine change what matters here.

- **Reading the prompt again is slow:** The llama.cpp [server](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) is documented as reusing the common start of consecutive requests. After a style change near the top of the prompt, a laptop reads the whole conversation again. Picking the current style gives `changed: false` and costs nothing.
- **The window is small:** With a 16,000-token window, a 4,000-byte style is a large share. Lower `max_bytes` for smaller windows.
- **Long rule lists are hard to follow:** The built-ins are three or four sentences each. The explanatory one asks for a note starting with "Why:", a fixed marker a test can check.

## How it was tested

{{verified}}

## In real tools

How five tools document the same job. Nothing here is copied from them.

- **Claude Code:** `/output-style` picks Default, Proactive, Concise, Explanatory, Learning or a Markdown file with `name`, `description` and `keep-coding-instructions` front matter. Custom styles are documented as dropping the coding instructions unless that key is true, and misspelt fields as ignored. [Output styles](https://code.claude.com/docs/en/output-styles), [prompt caching](https://code.claude.com/docs/en/prompt-caching)
- **Codex CLI:** `personality = "none"` is documented as removing the Personality section from the built-in instructions, and `friendly` and `pragmatic` as no longer selecting a style. [Config basics](https://learn.chatgpt.com/docs/config-file/config-basic)
- **opencode:** An agent's Markdown body is documented as replacing the provider's base prompt, with project instructions still added. [Agents](https://opencode.ai/docs/agents/)
- **Cline:** A rule file whose front matter does not parse is documented as still applied. [Cline rules](https://docs.cline.bot/customization/cline-rules)
- **Aider:** A conventions file loaded with `--read` is documented as read-only and cached when prompt caching is on. [Conventions](https://aider.chat/docs/usage/conventions.html)
