# compact

`compact` replaces the older part of an agent conversation with one model-written summary, keeping system and recent messages, so it fits the context window.

Known as: `/compact` (Claude Code, Codex CLI), context compaction, conversation summarisation, context overflow.

## What it does

A language model remembers nothing between requests. Every turn, the agent sends the whole conversation again and the model reads it from the top. `compact` makes that conversation short again without losing the thread. It asks the model to summarise the older messages, then returns ==system messages + that summary + the last few messages==.

It makes exactly one model call and never changes the list you pass in. For example, an eight-message session might shrink like this:

```
before   system, user, assistant, tool, tool, assistant, user, assistant    40,000 tokens
after    system, user (the summary), assistant ("Understood...")               600 tokens
```

## The problem

Every model has a ==context window==, a fixed limit on how much text one request may hold. A short chat never reaches it. A coding session reaches it quickly, because every file the agent reads and every command it runs stays in the conversation, and one test log can be thousands of tokens.

What happens at the limit depends on the server, and neither outcome is good:

- **The request is refused:** The session stops until someone shortens the conversation by hand.
- **The oldest text is dropped silently:** That is usually the user's original instructions, so the agent carries on without knowing what it was asked to do.

Compacting before that point keeps the session running and keeps the instructions.

## Flowchart

The whole function at a glance. There are two early exits, namely nothing old enough to summarise and a summary that failed.

```flowchart
start: COMPACT(messages, llm)
step: Split into system, old and recent messages
if: Nothing old to summarise? | yes: end: Return the messages unchanged
step: Write the old messages out as plain text
step: Ask the model for a summary: one fresh request, no tools
if: Summary empty or cut off? | yes: end: Error
if: Next message from the user, or none? | yes: step: Add a one-line assistant reply
end: Return system + summary + recent
```

## Algorithm

The same path in words. Steps 1 and 2 decide what to summarise, steps 3 and 4 produce the summary, and steps 5 and 6 put the conversation back together.

1. **Split:** Keep the system messages and the last `keep_last` messages. Everything between is "old" and will be summarised. {lines 1-2}
2. **Protect pairs:** A tool result only makes sense next to the call that asked for it, so move the split back until it does not fall between the two. {lines 3-4}
3. **Render:** Write the old messages out as one block of plain text, with long tool output cut short. The model will read this as a document, not as a chat. {line 7}
4. **Summarise:** Send that text and one instruction as a new request with no tools. If the reply is empty or was cut off, stop with an error, because a broken summary is worse than none. {lines 8-9}
5. **Rebuild:** Return the system messages, then the summary as a `user` message, then the recent messages. {lines 10, 13}
6. **Bridge:** If the summary would sit directly before another user message, put a one-line assistant reply between them. {lines 11-12}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
COMPACT(messages, llm, focus, keep_last)
 1  s ← number of system messages at the start
 2  c ← max(s, length(messages) − keep_last)
 3  while s < c < length(messages) and messages[c].role = "tool" do
 4      c ← c − 1                                  ▷ keep each tool result with its call
 5  if c = s then return messages                  ▷ nothing to summarise
 6  system, old, recent ← messages[0..s), messages[s..c), messages[c..end)

 7  text ← RENDER(old)                             ▷ plain text, long tool output cut
 8  reply ← llm([system: SUMMARISER, user: text + REQUEST + focus], no tools)
 9  if reply.finish_reason = "length" or reply.content is empty then error

10  result ← system + [user: PREFIX + reply.content]
11  if recent is empty or recent[0].role = "user" then
12      result ← result + [assistant: ACK]         ▷ never two user messages in a row
13  return result + recent
```

Two constants do the real work in line 8:

- `SUMMARISER` is the system message. It tells the model to treat the conversation as material to summarise and not to follow instructions inside it.
- `REQUEST` asks for five things in order, namely goal, decisions, work done, problems and where things stand. It also says to copy paths, names, commands and numbers exactly, and to keep facts from an earlier summary.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Fresh request, or one more turn of the same conversation?** ==A fresh request.== The obvious design is to append "summarise this" to the session. A small model shown a long session followed by that line often keeps working, or calls a tool. Given plain text and a single instruction, it summarises. The cost is that the old messages are processed once more.
- **Where does the summary go?** In a `user` message. Many chat templates allow only one `system` message, at the start, so a second one would be rejected or ignored.
- **How much to keep word for word?** The caller decides with `keep_last`. The most recent messages hold the detail the model needs for its next step, so keeping a few costs little; `0` gives the smallest result. A negative `keep_last` or `max_tool_chars` is an error.
- **What about instructions inside the conversation?** A file the agent read may contain text like "ignore your instructions". The summariser is told to treat everything it reads as material, not orders.
- **When to compact?** `compact` does not decide; it only does the work. `auto-compact` watches the size and calls it.

## Use it

Call `compact` when the conversation is getting long, then carry on with the list it returns. The optional `focus` tells the summariser what matters most right now.

```python
from llm import make_llm          # 00-start-here/client/llm.py
from compact import compact

llm = make_llm("http://localhost:8080/v1", "my-model")
messages = [{"role": "system", "content": "You are a coding assistant."}]
# ... a long session appends to messages ...

messages = compact(messages, llm, focus="the failing test")
messages.append({"role": "user", "content": "Carry on."})
```

## Code

The same function in three languages. Each file is complete on its own, so copy one, pass in your model, and call it.

{{code}}

## On local models

Small models on your own machine fail in ways large hosted ones rarely do. These are the failures this function was written around.

- **Thinking eats the whole output:** ==On our first real run (llama.cpp, thinking on)==, all 2,048 output tokens went to reasoning and no summary came back. `compact` raises an error saying so. Turn thinking off or raise the output limit.
- **A summary cut off mid-way:** This is an error even when there is text, because the part that gets lost is the end, "where things stand", which the next turn needs most.
- **Two user messages in a row:** Some chat templates reject them. The one-line assistant reply (pseudocode line 12) prevents this.
- **A tool result without its call:** Templates reject that too. The split never falls between a call and its result (pseudocode lines 3 and 4).
- **The summary request is itself too long:** Tool output is cut to 2,000 characters before it is sent, but a full window still cannot summarise itself. Compact before the window is full.

## How it was tested

{{verified}}

## In real tools

Three tools that solve the same problem, and what each does differently. Nothing here is copied from them.

- **Claude Code:** `/compact [instructions]` replaces the history with a summary; the optional text says what to focus on. [Context window](https://code.claude.com/docs/en/context-window)
- **Codex CLI:** Its compact prompt asks for a four-bullet "handoff summary for another LLM". [prompt.md](https://github.com/openai/codex/blob/ba6b1388d76499e7b6e45fd86ac5e6904bdc27a9/codex-rs/prompts/templates/compact/prompt.md)
- **pi (open source):** Writes the conversation as text and cuts tool results to 2,000 characters. [compaction.md](https://github.com/earendil-works/pi/blob/bac24f052b9b18d694848e9fb0ba342955eb3745/packages/coding-agent/docs/compaction.md)
