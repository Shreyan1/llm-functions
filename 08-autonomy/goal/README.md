# goal

`goal` keeps an agent working towards a stated goal across many rounds, until a check such as the test suite says it is met.

Known as: `/goal` (Claude Code, Codex CLI), Stop hook (Claude Code), `AfterAgent` hook (Gemini CLI), `--auto-test` (Aider).

## What it does

An agent stops when the model says it is done, which is often too early. `goal` wraps the agent and runs a *check* each time it stops. The check is a function you pass in, usually the test suite, or a short judgement by a model. If it fails, its output goes back to the agent as a new user message and the agent carries on. ==The check, not the model, decides when the work is finished==.

It stops when the goal is met, when the check keeps printing the same thing, or at a limit on rounds or model turns, and says which. A *round* is one run of the agent and one check:

```
round 1   agent: "Done, the tests should pass now."   check: FAILED test_add   ->  fed back
round 2   agent: fixes add(), "Fixed."                 check: 4 passed         ->  met, 2 rounds
```

## The problem

A plain agent loop ends the first time the model replies without asking for a tool. For a task with a clear finish line, such as "make the tests pass", that goes wrong in three ways:

- **Early stops:** The model says the tests pass without running them, or after fixing one failure of five.
- **Endless retries:** A loop that restarts the agent until the tests pass never ends on a task the model cannot do.
- **Retries that change nothing:** The agent makes the same edit and the same test fails the same way, round after round.

`goal` gives each of these an exit, and the returned conversation is still valid to send to the model again.

## Flowchart

The whole function at a glance. Each pass round the loop is one round, and each exit on the right is a status.

```flowchart
start: GOAL(messages, run_agent, check)
loop:
if: Round limit reached? | yes: end: Stop: max_rounds
step: Add the last check output, if any, as a user message
step: Run the agent with the turns that are left
step: Run the check
if: Check failed to run? | yes: end: Stop: check_error
if: Goal met? | yes: end: Stop: met
if: Same output a third time running? | yes: end: Stop: no_progress
if: Turn limit reached? | yes: end: Stop: max_turns
again:
```

## Algorithm

The same path in words, for one round. Steps 1 and 2 run the agent, steps 3 to 5 read the check, and step 6 prepares the next round.

1. **Limit:** Reject an empty conversation or a zero limit. Stop with `max_rounds` once that many rounds have run. From the second round on, add the last check's feedback as a user message. {lines 1-6, 19}
2. **Work:** Run the agent with the turns that are left and count the turns it used. Its errors go to the caller. {lines 7-8}
3. **Check:** Run the check. If it cannot run at all, stop with `check_error` and keep the work done so far. {lines 9-10}
4. **Met:** If the check says the goal is met, stop with `met`. {line 11}
5. **Progress:** A third identical output in a row stops with `no_progress`, and a spent turn budget stops with `max_turns`. {lines 12-15}
6. **Feedback:** Build the next user message from the check output, cut to its first and last 1,000 characters, with a note if it repeated. {lines 16-18}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
GOAL(messages, run_agent, check, max_rounds, max_turns)
 1  if messages is empty or max_rounds < 1 or max_turns < 1 then error
 2  convo ← copy of messages; rounds ← 0; turns ← 0
 3  last ← none; repeats ← 0; feedback ← none
 4  while rounds < max_rounds do
 5      if feedback ≠ none then
 6          convo ← WITH-USER(convo, feedback)          ▷ joins a last user message
 7      out ← run_agent(convo, max_turns − turns)       ▷ agent errors propagate
 8      convo ← out.messages; turns ← turns + out.turns; rounds ← rounds + 1
 9      result ← check(convo)
10      if check failed then return REPORT("check_error", error text)
11      if result.met then return REPORT("met", result.output)
12      if result.output = last then repeats ← repeats + 1 else repeats ← 0
13      last ← result.output
14      if repeats = 2 then return REPORT("no_progress", last)
15      if turns ≥ max_turns then return REPORT("max_turns", last)
16      feedback ← FEEDBACK + CLIP(last)         ▷ head and tail, 2,000 characters
17      if repeats = 1 then feedback ← feedback + SAME_NOTE
18      feedback ← feedback + CONTINUE
19  return REPORT("max_rounds", last)
```

`REPORT` returns the status, conversation, rounds, turns and output. `judge` is a ready-made check that asks a model instead:

```pseudocode
JUDGE(messages, llm, condition)
1  if condition is blank then error
2  text ← RENDER(last 8 messages, system ones left out)   ▷ each cut to 1,000
3  reply ← llm([system: JUDGE_SYSTEM, user: text + condition + REQUEST], no tools)
4  answer ← trim(reply.content)
5  if answer is empty then error
6  first ← first line of answer, leading * # > - _ ` ' " removed, in capitals
7  met ← first starts with "MET" and its fourth character is not a letter
8  return {met, output: answer}
```

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Who decides the goal is met?** The check, never the agent. A test command is the most reliable check because it gives the same answer every time. `judge` covers goals no command can test, and it runs as a fresh request so the agent cannot talk it round.
- **What goes back to the agent?** The check output, cut to its head and tail, because compilers print the first error first and test runners print the summary last. A small model acts on a concrete failure far better than on "keep going".
- **What counts as no progress?** The same check output three rounds in a row. The second time adds a note asking for a different approach. ==Output that changes every run, such as timings, hides a lack of progress==, so strip it in your check.
- **Why two limits?** Rounds bound how often the work is checked, and turns bound the cost. `run_agent` receives the turns left, so the turn limit holds inside a round too.
- **What if the check cannot run?** A missing test command is not a failed test, and its error would send the agent after the wrong problem. `goal` stops with `check_error` and keeps the conversation.
- **Check before the first round?** No. A goal that is already met costs one round, and the loop stays simple.

## Use it

Pass in your agent, such as `agent-loop`, and a check. Here the goal is met when the test suite exits with 0.

```python
import subprocess
from llm import make_llm               # 00-start-here/client/llm.py
from agent_loop import agent_loop      # 01-loop/agent-loop
from goal import goal

llm = make_llm("http://localhost:8080/v1", "my-model")
run_agent = lambda m, n: agent_loop(m, llm, my_tools, my_run_tools, max_turns=min(n, 20))
def run_tests(messages):
    p = subprocess.run(["pytest", "-q"], capture_output=True, text=True, timeout=600)
    output = p.stdout[-3000:].rsplit(" in ", 1)[0]     # drop the timing, so repeats are seen
    return {"met": p.returncode == 0, "output": output}
out = goal([{"role": "user", "content": "Make the tests in tests/ pass."}], run_agent, run_tests)
print(out["status"], out["rounds"], out["output"])
```

## Code

The same function in three languages. Each file is complete on its own, so copy one and pass in your agent and check.

{{code}}

## On local models

Small models on your own machine fail in ways large hosted ones rarely do. These are the failures this function was written around.

- **Claiming success without evidence:** Small models often say "all tests pass" without running them. The check decides instead, and `judge` is told that the assistant's word is not evidence.
- **Repeating the same fix:** A third identical check output stops the run with `no_progress` (pseudocode line 14).
- **Messy verdicts:** The judge's `**NOT MET**` or `Met.` are read correctly, and anything unclear counts as not met (judge pseudocode lines 6 and 7).
- **Two user messages in a row:** When `agent-loop` stops on empty replies, its conversation ends with a user message, and some chat templates reject a second one. The feedback is joined onto it (pseudocode line 6).
- **Small context windows:** Check output is cut to 2,000 characters, and the judge reads only the last eight messages, each cut to 1,000.

## How it was tested

{{verified}}

## In real tools

Five tools that keep an agent going towards a goal. Nothing here is copied from them.

- **Claude Code `/goal`:** Documented as a prompt-based Stop hook. After each turn a small fast model judges the condition from the conversation alone, as not yet met (its reason becomes guidance), met or impossible. [Keep Claude working toward a goal](https://code.claude.com/docs/en/goal)
- **Claude Code Stop hooks:** A Stop hook is documented as able to block stopping, until it has blocked eight times in a row with no tool call in between. [Hooks guide](https://code.claude.com/docs/en/hooks-guide)
- **Codex CLI:** `/goal` is documented as an objective that continues within a budget. The model may mark it complete only against concrete evidence, and a continuation turn with no tool call suppresses the next one. [Using Goals in Codex](https://developers.openai.com/cookbook/examples/codex/using_goals_in_codex)
- **Gemini CLI:** An `AfterAgent` hook that returns `deny` is documented to reject the response and send its reason to the agent as a new prompt. [Hooks reference](https://geminicli.com/docs/hooks/reference/)
- **Aider:** `--auto-test` is documented to run `--test-cmd` after each edit and fix a non-zero exit. Its source allows three reflections. [Linting and testing](https://aider.chat/docs/usage/lint-test.html), [base_coder.py](https://github.com/Aider-AI/aider/blob/5dc9490bb35f9729ef2c95d00a19ccd30c26339c/aider/coders/base_coder.py)
