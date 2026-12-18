# side-question

`side-question` asks the model a quick question about the current agent conversation in one separate request, without adding the question or answer to it.

Known as: `/btw` (Claude Code, Codex CLI), `/side` (Codex CLI), side question, side chat.

## What it does

While an agent works, you often want to ask something small, such as which file it changed or what port the server used. `side-question` sends the conversation plus your question to the model once, with no tools to run, and returns the answer as a string.

==The conversation is not changed==. Nothing is appended to it. Because it only reads, it works mid-turn, even while a tool is running. For example:

```
messages   system, user, assistant, tool, assistant                (unchanged)
request    system, user, assistant, tool, assistant, user (question)
returns    "routes/login.py"
```

## The problem

The obvious way to ask is to type the question into the main conversation. That has two costs:

- **The question becomes an instruction:** The model treats a new user message as the next thing to do, so a passing question can derail the task.
- **The question and answer stay in the context window:** They are sent again with every later request, taking room the task needs.

A separate request avoids both, as long as the model is told plainly that this is a side question.

## Flowchart

The whole function at a glance. Two repairs make the copied conversation valid to send, then one model call gives the answer or an error.

```flowchart
start: SIDE-QUESTION(messages, llm, question)
if: Question blank? | yes: end: Error
step: Copy the messages
step: Add a placeholder result for each unfinished tool call
if: Last message from the user? | yes: step: Add a one-line assistant bridge
step: Add the question inside the side-question instruction
step: Ask the model once, with no tools
if: Reply has text? | yes: end: Return the text
if: Reply has a tool call? | yes: end: Error, call not run
end: Error, empty answer
```

## Algorithm

The same path in words. Steps 1 and 2 set up the request, steps 3 and 4 repair it, and steps 5 and 6 ask and read the reply.

1. **Check:** A blank question is an error, and the model is not called. {line 1}
2. **Copy:** Work on a copy, so the caller's list is never touched. {line 2}
3. **Repair:** Mid-turn, some tool calls have no result yet, and chat templates reject that. Give each a `(still running)` result, which is true. {lines 3-7}
4. **Bridge:** If the conversation ends with an unanswered user message, add a short assistant line, so the question is not a second user message in a row. {lines 8-9}
5. **Ask:** Append the question inside the side-question instruction and call the model once. {lines 10-11}
6. **Answer:** Return the reply text. A tool call is never run. With text beside it the call is ignored, and with no text it is an error. An empty reply is an error too. {lines 12-15}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
SIDE-QUESTION(messages, llm, question, tools)
 1  if question is blank then error
 2  request ← copy of messages
 3  last ← index of the last assistant message
 4  if last exists and every message after it has role "tool" then
 5      for each call in messages[last].tool_calls do
 6          if no tool message answers call.id then
 7              append [tool, call.id: "(still running)"] to request
 8  if request ends with a user message then
 9      append [assistant: "(working on it)"] to request  ▷ no two users in a row
10  append [user: REQUEST + question] to request
11  reply ← llm(request, tools)                   ▷ tools are only passed through
12  answer ← trim(reply.content)
13  if answer is not empty then return answer      ▷ a call next to text is ignored
14  if reply has a tool call then error            ▷ never run it
15  error                                          ▷ empty answer
```

`REQUEST` in line 10 says this is a side question, not part of the task, so the model should answer briefly from the conversation only, not continue the task or call tools, and say so if the answer is not there.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Rewrite the conversation as text, or send it as it is?** Send it as it is. `compact` writes the old messages out as plain text with long tool output cut short, but here the answer often needs an exact detail, such as a path or a port, that cutting would lose. Unchanged messages also let a caching server reuse its work.
- **Drop unfinished tool calls, or add placeholders?** Placeholders. Dropping hides what the agent is doing now, a likely question. `(still running)` is true.
- **Merge a pending user message, or bridge it?** A bridge line. Merging edits a message already sent, and the model might read both as one and start the task.
- **What if the reply has a tool call?** A call is never run, because there is no tool runner here. If there is text, ==return the text== and ignore the call, since small models often answer and also emit a call. With no text it is an error. An empty reply is an error too, because an empty string looks like a real answer.
- **Should the side request have read-only tools?** No. Codex CLI's source allows non-mutating tools in a forked side thread; Claude Code's docs give none. We give none, so no tool runner is needed.
- **Why take `tools` at all?** It is optional, for caching servers. Some chat templates write tool definitions at the start of the prompt, so passing the main loop's list keeps the start of the request identical. The tools are only passed through, never run.

## Use it

Pass a snapshot of the live message list and print the answer. Do not append anything to `messages` afterwards.

```python
from llm import make_llm              # 00-start-here/client/llm.py
from side_question import side_question

llm = make_llm("http://localhost:8080/v1", "my-model")
messages = [{"role": "system", "content": "You are a coding assistant."}]
# ... the agent loop keeps appending to messages ...

print(side_question(list(messages), llm, "Which file did we change first?"))
# messages is exactly as before: do not append the question or the answer
```

If the conversation already fills the context window, the side request will not fit either; run `compact` first.

## Code

The same function in three languages. Each file is complete on its own, so copy one, pass in your model, and call it.

{{code}}

## On local models

Small models handle a mid-turn conversation worse than large hosted ones. These are the failures this function was written around.

- **A tool call without a result:** Chat templates reject it. `(still running)` placeholders fill the gap (pseudocode lines 3 to 7).
- **Two user messages in a row:** Templates reject this too. A one-line assistant bridge prevents it (pseudocode lines 8 and 9).
- **The model carries on with the task:** Small models continue the conversation they see. The instruction forbids it; a call alone is an error, and a call next to text is ignored.
- **Tool calls written as text:** The client turns them into real calls, so pseudocode lines 12 to 14 handle them instead of returning markup as the answer.
- **Only thinking:** The client strips `<think>` blocks. If nothing is left, the answer is empty and `side_question` raises an error (pseudocode line 15).

## How it was tested

{{verified}}

## In real tools

Two tools that offer the same command, and what each does differently. Nothing here is copied from them.

- **Claude Code:** `/btw` is documented as seeing the full conversation, with no tool access, a single response, nothing added to the history, and use while Claude is busy. [Commands](https://code.claude.com/docs/en/commands), [Side questions with /btw](https://code.claude.com/docs/en/interactive-mode)
- **Codex CLI source:** A side conversation marks inherited history as reference context only and allows non-mutating tools. [side_conversation.rs](https://github.com/openai/codex/blob/ba6b1388d76499e7b6e45fd86ac5e6904bdc27a9/codex-rs/context-fragments/src/side_conversation.rs)
- **Codex CLI:** `/side` and `/btw` open a side chat and leave the main transcript unchanged. [Slash commands](https://developers.openai.com/codex/cli/slash-commands)
