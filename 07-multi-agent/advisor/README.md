# advisor

`advisor` lets a working model ask a second, stronger model for advice mid-task, sending it a short, bounded view of the conversation.

Known as: advisor tool (Claude API), architect and editor models (Aider), Rubber Duck (GitHub Copilot CLI), second opinion, consulting a stronger model.

## What it does

An agent often runs on a small, fast *working model*, the one that calls tools. Some moments need more judgement than it has, such as an error that keeps coming back or a change that is hard to undo. At those moments it calls the `advisor` tool. A second model gets the user's requests, recent tool calls with clipped results, the latest plan and the question, and ==its advice comes back as the tool result==.

`advisor_tool()` returns the tool definition, and `advisor(arguments, messages, llm, calls_used)` runs one call, with the advisor model as `llm`. For example:

```
working model   advisor {"question": "The test still fails after my fix. What next?"}
advisor sees    first request, two tool steps, latest plan, the question    (about 500 characters)
tool result     "Advice from the advisor: Install PyYAML; the error is a missing package..."
```

## The problem

Running a whole session on the stronger model is slow and costly. Asking it now and then is cheap, but naive asking goes wrong:

- **The whole conversation does not fit:** A coding session is mostly file contents and command output. Sent in full, it overflows the advisor's context window.
- **The working model leans on it:** A small model may call the advisor every turn, which brings the cost back, so the calls need a limit kept outside the model.
- **A failed advisor stops the task:** If the second model is down or says nothing, an error would end a session that could have carried on.

## Flowchart

The whole function at a glance. Every exit returns text the working model can read.

```flowchart
start: ADVISOR(arguments, messages, llm, calls_used)
if: Session limit reached? | yes: end: Return a note, no model call
step: Read the question, or use a general review
step: Collect the first request, tool steps and latest plan
step: Keep the newest steps that fit the budget
step: Ask the advisor once, with no tools
if: Request failed? | yes: end: Return a note saying so
if: Reply empty? | yes: end: Return a note saying so
if: Cut off at the output limit? | yes: step: Mark the advice as cut off
end: Return the advice, clipped, and the new count
```

## Algorithm

The same path in words. Steps 1 and 2 read the call, 3 and 4 build the view, and 5 and 6 ask and answer.

1. **Check the limit:** If the caller's count has reached `max_calls`, return a note telling the working model to carry on alone, without calling the advisor. {lines 1-2}
2. **Read the question:** Take the `question` string from the call's arguments. If there is none, ask for a general review, because the call itself says the model wants help. {lines 3-4}
3. **Gather:** In one pass, keep the first user request, later requests, each tool call that has a result, and the newest assistant text as the plan, all clipped. {lines 5-13}
4. **Fit:** The first request, the plan and the question always go in. Add steps from newest to oldest until the next one does not fit in `max_context_chars`, and say how many older steps were left out. {lines 14-18}
5. **Ask:** Send the view in one fresh request with no tools. The call now counts, and a failure becomes a note. {lines 19-20}
6. **Answer:** Return the advice, clipped to `max_answer_chars` and marked if it was cut off. An empty reply becomes a note, and the last allowed call says so. {lines 21-26}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
ADVISOR(arguments, messages, llm, calls_used, max_calls, max_context, max_answer)
 1  if calls_used < 0 or any limit < 1 then error
 2  if calls_used ≥ max_calls then return LIMIT, "limit", calls_used  ▷ no call
 3  question ← "question" string in arguments, or GENERAL if none  ▷ or "query"
 4  question ← CLIP(question, max_context ÷ 4)
 5  first ← none; plan ← ""; calls ← {}; steps ← []; cap ← max_context ÷ 8
 6  for each m in messages do                         ▷ system messages are skipped
 7      if m is the first user message then first ← CLIP(m, max_context ÷ 4)
 8      else if m.role = "user" then steps ← steps + [CLIP(m, cap)]
 9      else if m.role = "assistant" then
10          if m.content is not blank then plan ← m.content   ▷ newest text wins
11          calls[c.id] ← (c.name, c.arguments) for each tool call c in m
12      else if m.role = "tool" and calls has m.tool_call_id then
13          steps ← steps + [call with CLIP(args, cap ÷ 2), CLIP(m, cap ÷ 2)]
14  room ← max_context − length of question, first and CLIP(plan, max_context ÷ 4)
15  k ← length(steps)
16  while k > 0 and length(steps[k − 1]) ≤ room do       ▷ newest first
17      room ← room − length(steps[k − 1]); k ← k − 1
18  view ← first + "k steps left out" + steps[k..] + plan + question
19  used ← calls_used + 1; reply ← llm([system: ADVISOR, user: view], no tools)
20  if the request failed then return FINISH(FAILED + error, "failed")
21  advice ← trim(reply.content)                      ▷ any tool call is ignored
22  if advice is empty then return FINISH(EMPTY, "empty")
23  status ← "cut_off" if reply.finish_reason = "length", else "ok"
24  return FINISH(ADVICE + CUT mark if cut off + CLIP(advice, max_answer), status)
FINISH(text, status)
25  if used = max_calls then text ← text + LAST       ▷ "that was the last call"
26  return text, status, used
```

The result holds `text` (the tool result), `status` and `calls_used`, the count to pass next time. `CLIP` keeps the start of a text and says how much was cut.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Whole transcript, or a short view?** A short view. The Claude API's advisor tool is documented as sending the full transcript, which suits large hosted windows. A local advisor may have 16,000 tokens, so `max_context_chars` (8,000 by default) bounds the view.
- **What is left out?** The system prompt and tool definitions describe the working model's job, not the problem. Older assistant text is superseded by the newest plan, and calls still waiting for a result, this one included, have nothing to show. When the budget runs out the oldest steps go, and a note counts them so the advisor knows the view is partial.
- **Does the working model write a question?** Yes. The Claude API's advisor takes no input, but saying what it is stuck on focuses a small advisor's answer. A missing question becomes a general review.
- **Who keeps the count?** The caller passes `calls_used` in and stores the one that comes back, so the function holds no state. A call counts once sent, even if it fails.
- **Why are advisor failures not errors?** The advice is optional, so a failed request, an empty reply or the limit all come back as a note telling the working model to carry on. Only bad limits from the caller raise.
- **Why no tools for the advisor?** Tools would need a runner and a loop, which is what `subagent` is for.

## Use it

Give the working model `advisor_tool()`, run its calls with `advisor`, and keep the count.

```python
from llm import make_llm                        # 00-start-here/client/llm.py
from advisor import advisor, advisor_tool

worker = make_llm("http://localhost:8080/v1", "small-model")
strong = make_llm("http://localhost:8081/v1", "large-model")
tools, used = my_tools + [advisor_tool()], 0    # used: advisor calls this session
# ... in your loop, when the worker calls "advisor":
out = advisor(call["function"]["arguments"], messages, strong, used, max_calls=3)
used = out["calls_used"]
messages.append({"role": "tool", "tool_call_id": call["id"], "content": out["text"]})
```

## Code

The same function in three languages. Each file is complete on its own, so copy one, pass in your advisor model, and call it.

{{code}}

## On local models

Small models fail in ways large hosted ones rarely do, on both sides of this call. These are the failures handled here.

- **The question under another name, or none:** `query` and `prompt` are accepted, and no question gets a general review (pseudocode line 3).
- **Calling the advisor every turn:** The session limit stops it (pseudocode line 2), and the last allowed call says so (pseudocode line 25).
- **Thinking eats the whole output:** An advisor that writes nothing gets a note, not an error (pseudocode line 22).
- **The advisor calls a tool:** The call is never run, and any text beside it is the advice (pseudocode line 21).
- **A small advisor window:** Lower `max_context_chars`. The first request, plan and question each get at most a quarter of it.

## How it was tested

{{verified}}

## In real tools

Five tools that use a second model, and what their public docs say. Nothing here is copied from them.

- **Claude API:** The advisor tool is documented as taking no input and giving the advisor the full transcript, with no tools. `max_uses` caps calls per turn, a conversation cap is left to the client, and a failed call returns an error result while the executor continues. [Advisor tool](https://platform.claude.com/docs/en/agents-and-tools/tool-use/advisor-tool)
- **Aider:** Architect mode is documented as having the main model propose a solution and an editor model turn it into file edits. [Chat modes](https://aider.chat/docs/usage/modes.html)
- **Cline:** Documented as allowing different models for Plan and Act, with the planning context carried over to Act. [Plan and Act](https://docs.cline.bot/features/plan-and-act)
- **opencode:** Documented as letting each agent, including subagents, set its own model. [Agents](https://opencode.ai/docs/agents/)
- **GitHub Copilot CLI:** Rubber Duck is documented in GitHub's blog as an experimental reviewer from another model family, called after drafting a plan or when stuck, returning a short list of concerns. [Second opinion](https://github.blog/ai-and-ml/github-copilot/github-copilot-cli-combines-model-families-for-a-second-opinion/)
