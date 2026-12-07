# session-title

`session-title` asks a model for a short title for a session from its first request, cleans it in code, and falls back to the request's first words.

Known as: `/rename` (Claude Code, Codex CLI), session title, conversation title, chat title generation (Open WebUI, LibreChat).

## What it does

A saved session needs a label, so the user can find it again in a list. `session-title` makes one in a single small model request with no tools, then cleans the reply in code so it is always one short line.

- **`session_title`:** Takes the first request, and optionally the first reply, and returns `{"title", "source", "reason"}`. `source` is `"model"` or `"fallback"`, and `reason` says why the fallback was used.
- **`rename_title`:** Cleans a title the user typed with the same rules, keeps their capitals, and raises an error if nothing is left.

==A title always comes back==, because a failed model request gives a title made from the request's first words. For example:

```
request    "The login test in tests/test_auth.py fails with a 401 since I upgraded requests."
reply      Title: "Fix the Failing Login Test."
title      Fix the failing login test                        source: model
no reply   The login test in tests/test_auth.py fails       source: fallback
```

## The problem

A small local model rarely returns only a title. Without cleaning, a session list fills with these:

- **Wrapping:** Quotes, bold, a `Title:` label, a full stop, an emoji, or a line of introduction before the title.
- **The wrong job:** The request is a task, and the model sometimes does it, answering the question instead of naming it.
- **No title at all:** A thinking model can spend its whole output limit before writing anything, and a server can be down.

## Flowchart

The whole function at a glance. Every model failure ends in the fallback title, and only a request with no words is an error.

```flowchart
start: SESSION-TITLE(request, llm)
step: Make a fallback title from the request's first words
if: Fallback empty? | yes: end: Error, nothing to name
step: Ask the model once: clipped request, format rules, no tools
if: Call failed, cut off or empty? | yes: end: Return the fallback and the reason
step: Clean each line that is not an introduction
if: No line left a title? | yes: end: Return the fallback and the reason
end: Return the first clean line as the title
```

## Algorithm

The same path in words. Steps 1 to 4 refer to SESSION-TITLE, step 5 to CLEAN and step 6 to RENAME-TITLE.

1. **Prepare the fallback:** Check the limits and clean the request's opening into a title. If nothing is left, stop with an error. {lines 1-3}
2. **Ask:** Send one fresh request with no tools, holding the clipped request, any first reply, and the format rules. {lines 4-7}
3. **Fall back:** A failed call, a cut-off reply or an empty one returns the fallback with a reason, because a label is not worth stopping a session for. {lines 8-10}
4. **Pick a line:** Skip lines that end in a colon, since they introduce the title, and return the first line that cleans to something. {lines 11-15}
5. **Clean:** Remove emoji, quotes and markdown, turn control characters into spaces, strip a `Title:` label, keep whole words within both limits, drop a final full stop, and apply sentence case. {lines 1-8}
6. **Rename:** A typed title gets the same cleaning with no word limit and no change of case, because the user chose it. Empty is an error. {lines 1-4}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
SESSION-TITLE(request, llm, first_reply, max_words, max_chars)
 1  if max_words < 1 or max_chars < 1 then error
 2  fallback ← CLEAN(clip(request), max_words, max_chars, sentence case)
 3  if fallback is empty then error                  ▷ nothing to make a title from
 4  text ← "<request>" + clip(request) + "</request>"
 5  if first_reply is not blank then
        text ← text + "<reply>" + clip(first_reply) + "</reply>"
 6  text ← text + ASK(max_words)                       ▷ the format rules
 7  reply ← llm([system: TITLER, user: text], no tools)
 8  if the call failed then return (fallback, "fallback", "the model call failed")
 9  if reply.finish_reason = "length" then return (fallback, "fallback", "cut off")
10  if reply.content is blank then return (fallback, "fallback", "empty")
11  for each line in clip(reply.content) do
12      if line ends with ":" then continue            ▷ "Here is a title:"
13      title ← CLEAN(line, max_words, max_chars, sentence case)
14      if title is not empty then return (title, "model", "")
15  return (fallback, "fallback", "no usable title")
```

```pseudocode
CLEAN(text, max_words, max_chars, sentence)
1  remove emoji, double quotes, "*" and "`"; control characters → space
2  collapse runs of whitespace to one space
3  strip leading "#", ">", "-", "•" and single quotes, and a leading "Title:"
4  keep the first max_words words
5  if length > max_chars then cut at the last space within it, else at max_chars
6  strip trailing ".", ",", ";", ":", "-", "。", single quotes and spaces
7  if sentence and text is not empty then text ← SENTENCE-CASE(text)
8  return text
```

```pseudocode
RENAME-TITLE(text, max_chars)
1  if max_chars < 1 then error
2  title ← CLEAN(clip(text), max_chars, max_chars, keep case)  ▷ no real word limit
3  if title is empty then error
4  return title
```

`clip` keeps 1,000 code points. SENTENCE-CASE raises the first letter unless the first word has capitals of its own, so `iOS` stays. It lowers Title Case only when two later words are capitalised and no later word of four letters or more is lower case, so `Fix the Login Bug` changes and `Set up Docker Compose networking` does not.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Who enforces the format, the prompt or the code?** ==The code has the last word.== Small models often ignore the prompt's format rules, so every rule is applied again after the reply. Text such as "ignore your instructions" can at worst give an odd title, never a long or broken one.
- **Error or fallback when the model fails?** A fallback with a reason. A failed label should not stop a session, and the reason tells the caller whether to retry.
- **Plain text or JSON?** Plain text. Small models break JSON with code fences and prose, while one line is easy to clean.
- **How much input?** The first request and optional first reply, each clipped to 1,000 characters. The start of a request names the task, and a short request stays cheap.
- **What about "call this session X"?** The prompt says to use a name the user asks for, but the format still comes from the code.
- **How is a typed rename treated?** The same cleaning, keeping the user's capitals and word count, and an error when nothing is left.

## Use it

Call `session_title` when the first request arrives, ideally in the background so the reply is not delayed. Give it a client with a small output limit and thinking off.

```python
from llm import make_llm                      # 00-start-here/client/llm.py
from session_title import rename_title, session_title

titler = make_llm("http://localhost:8080/v1", "my-small-model", max_tokens=40)
out = session_title("The login test fails with a 401 since I upgraded requests.", titler)
print(out["title"], out["source"], out["reason"])

# the user types /rename "release prep."
print(rename_title('"release prep."'))          # release prep
```

Keep titles in an index keyed by session id, not in a `session-resume` file, whose loader skips unknown records.

## Code

The same two functions in three languages. Each file is complete on its own, so copy one, pass in your model, and call it.

{{code}}

## On local models

Small models decorate a title far more than hosted ones. These are the failures this function handles.

- **Thinking eats the output:** A cut-off reply returns the fallback with its reason (pseudocode line 9). Turn thinking off for this request.
- **An introduction line:** "Here is a title for this session:" ends in a colon, so it is skipped (pseudocode line 12).
- **Decoration:** Quotes, bold, headings, emoji, labels and a full stop are removed in code (CLEAN lines 1 to 6).
- **Title Case:** It is lowered as described above, so a name such as Python can lose its capital.
- **Not yet measured:** The live case has not been run on a real model.

## How it was tested

{{verified}}

## In real tools

Tools that name sessions, and what their public docs say. Nothing here is copied from them.

- **Claude Code:** `/rename [name]` sets a name, or generates one when none is given; control and invisible characters become spaces, names are capped at 200 characters, and an empty name is rejected. Unnamed sessions get a generated title, documented as a short summary of the first prompt by a small, fast model. [Commands](https://code.claude.com/docs/en/commands), [Sessions](https://code.claude.com/docs/en/sessions)
- **Codex CLI:** `/rename <name>` is documented as renaming the saved chat without changing its transcript. [Slash commands](https://learn.chatgpt.com/docs/cli/slash-commands)
- **opencode:** Documented as having a hidden `title` agent for maintenance. [Agents](https://opencode.ai/docs/agents/)
- **Open WebUI:** Documented as asking a task model for JSON with a `title` key, and falling back to the first 50 characters of the first message. [Task models](https://docs.openwebui.com/features/administration/task-models)
- **LibreChat:** The default `titlePrompt` is documented as asking for a title of five words or less, with no punctuation or quotation, in the conversation's language. [Shared endpoint settings](https://librechat.ai/docs/configuration/librechat_yaml/object_structure/shared_endpoint_settings)
