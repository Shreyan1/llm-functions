# loop

`loop` runs the same prompt again and again, such as a build check every five minutes, until it reports done or hits a limit.

Known as: `/loop` (Claude Code, Qwen Code, Hermes Agent), scheduled tasks, polling, babysitting a build or pull request.

## What it does

Some work waits on something outside the agent, such as a build or a deploy. `loop` calls one *run*, a function you pass in that is usually one agent run, again and again with a delay between, until the run says there is nothing left to watch. The clock and the sleep are passed in too.

- It stops on ==a line that holds only the done marker==, after too many failed runs in a row, after `max_runs` runs, or before a run that would start after `max_seconds`. The result says which.
- In *self-paced* mode a reply may set the next delay with a line such as `WAIT 120`, kept within bounds.
- Each run sees the same prompt plus a short note about the previous run, never the whole history.

```
run 1   "The build is still running."               sleep 300
run 2   "Still running, step 4 of 5."               sleep 300
run 3   "The build passed.  LOOP_DONE"              stop: done, 3 runs
```

## The problem

Asking an agent to "keep an eye on the deploy" goes wrong when nothing outside the model keeps time.

- **It never stops, or stops at once:** A bare `while` loop runs until killed, and an agent told to wait inside one run gives up or polls in a tight loop.
- **Runs pile up:** A timer that fires regardless can start a run while the last one is still working.
- **The context fills up:** Feeding every earlier run into the next makes each request longer than the last.

## Flowchart

The whole function at a glance. Each pass round the loop is one run, and each exit is a status.

```flowchart
start: LOOP(prompt, run, now, sleep, limits)
if: Bad prompt or limits? | yes: end: Error
loop:
step: Build the text: prompt, run number, note on the last run
step: Run it and wait for it to finish
if: Too many failures in a row? | yes: end: Stop: failed
if: Reply has the done line? | yes: end: Stop: done
step: Delay: the reply's WAIT if self-paced, else the interval
if: Run limit reached? | yes: end: Stop: max_runs
if: Next run past the time limit? | yes: end: Stop: max_time
step: Sleep for the delay
again:
```

## Algorithm

The same path in words. Steps 1 and 2 prepare a run, steps 3 and 4 run it, and steps 5 and 6 decide when the next one happens.

1. **Check:** Reject an empty prompt or marker, intervals out of order or a zero limit, because each would make the loop never run or never stop. Then write the rules for the model and start the clock. {lines 1-4}
2. **Build:** Join the prompt, the run number, the note about the previous run and the rules. {lines 5-6}
3. **Run:** Call `run` and wait for it to return, so runs never overlap. {lines 7-8}
4. **Read:** An error or a blank reply is a failure, and enough in a row stop the loop. A good reply resets the streak and stops the loop if it has the done line. The error or reply, cut short, becomes the next note. {lines 9-17}
5. **Delay:** A valid `WAIT` line sets the delay when self-paced, clamped to the bounds. Otherwise it is `interval`. {lines 18-19}
6. **Wait or stop:** Stop without sleeping after the last allowed run, or if the next run would start at or after `max_seconds`. Otherwise sleep and go round again. {lines 20-23}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
LOOP(prompt, run, now, sleep, limits)
 1  if prompt is blank or marker is blank then error
 2  if not 1 ≤ min ≤ interval ≤ max or a limit < 1 then error
 3  rules ← DONE_RULE(marker) + (PACE_RULE(min, max) if self_paced)
 4  start ← now(); runs ← 0; failures ← 0; streak ← 0; note ← FIRST
 5  while runs < max_runs do
 6      text ← prompt + "run (runs + 1) of max_runs" + note + rules
 7      runs ← runs + 1
 8      reply ← run(text)                          ▷ the next run waits for this one
 9      if run failed or reply is blank then
10          failures ← failures + 1; streak ← streak + 1; wait ← none
11          note ← FAILED + CLIP(error, note_chars)
12          if streak ≥ max_failures then return REPORT("failed")
13      else
14          streak ← 0
15          done, wait, kept ← READ(reply, marker)
16          if done then return REPORT("done")
17          note ← PREVIOUS + CLIP(kept, note_chars)   ▷ never the whole history
18      if self_paced and wait ≠ none then delay ← clamp(wait, min, max)
19      else delay ← interval
20      if runs = max_runs then leave the loop     ▷ no sleep after the last run
21      if now() − start + delay ≥ max_seconds then return REPORT("max_time")
22      sleep(delay)
23  return REPORT("max_runs")
```

`READ` looks at whole lines only, so a sentence that mentions the marker does not stop the loop:

```pseudocode
READ(reply, marker)
1  done ← false; wait ← none; kept ← empty list
2  for each line in reply do
3      bare ← line without spaces, *, _, ` or . at either end
4      if bare = marker then done ← true
5      else if bare is "WAIT " (any case) + 1 to 7 digits then wait ← that number
6      else append line to kept                    ▷ a bad WAIT line stays as text
7  return done, wait, kept joined and trimmed
```

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **What does a run get from the one before?** Only a note, the previous reply cut to `note_chars` or the error, so every request stays the same size. A run that needs more can keep state in a file.
- **Who keeps time?** The caller, through `now` and `sleep`, so tests run instantly and a sleep can listen for a cancel.
- **Is the delay counted from the start of a run or its end?** From the end, so a slow run pushes the next one back and missed runs are never caught up.
- **How strict is the `WAIT` line?** Very. Only `WAIT` and up to seven digits counts, so `WAIT 5m` is ignored and `interval` is used. A number outside the bounds is clamped, because the intent, sooner or later, is still clear.
- **How does a run say it is finished?** With a line that holds only the marker, which you choose. It is plain text, not a tool call, so any model can produce it.
- **Why stop on failures in a row, not in total?** ==One dropped request an hour should not end a day-long watch==, but three in a row usually mean something is broken.

## Use it

Pass in a run, here one `agent-loop` run, and the real clock. This watches a deploy for up to four hours.

```python
import time
from llm import make_llm               # 00-start-here/client/llm.py
from agent_loop import agent_loop      # 01-loop/agent-loop
from loop import loop

llm = make_llm("http://localhost:8080/v1", "my-model")
def run(text):
    out = agent_loop([{"role": "user", "content": text}], llm, my_tools, my_run_tools, max_turns=10)
    return out["messages"][-1]["content"]
out = loop("Run `deployctl status v2.3` and report what it says.", run,
           time.monotonic, time.sleep, self_paced=True, max_seconds=4 * 3600)
print(out["status"], out["runs"], out["reply"])
```

## Code

The same function in three languages. Each file is complete on its own, so copy one and pass in your run, clock and sleep.

{{code}}

## On local models

Small models on your own machine fail in ways large hosted ones rarely do. These are the failures this function handles.

- **Wrapped markers:** Small models write `**LOOP_DONE**` or `WAIT 120.`, so markdown and full stops at either end of a line are ignored (READ line 3).
- **Saying the marker too early:** "I will reply LOOP_DONE when it passes" does not stop the loop, because only a line that holds nothing but the marker counts (READ line 4).
- **Odd delays:** `WAIT 0` and `WAIT 99999` are clamped to the bounds, and `WAIT 5 minutes` is ignored (pseudocode line 18, READ line 5).
- **Empty replies:** A thinking model can spend its whole output on reasoning. A blank reply counts as a failure, not as "nothing changed" (pseudocode line 9).
- **Never saying the marker:** On Qwen3.5-2B the model wrote "the task is finished" but never the `LOOP_DONE` line, so the loop ran to its limit. Qwen3.5-4B wrote it every run. With a small model, or whenever your run function can see the condition itself, such as a build status or an exit code, add the marker in code.

## How it was tested

{{verified}}

## In real tools

Five tools that run a prompt on a schedule. Nothing here is copied from them.

- **Claude Code `/loop`:** Documented as running a prompt on a fixed interval or, with none given, after a delay the model picks between one minute and one hour. Runs fire between turns, missed runs are not caught up, and loops expire after 30 days. [Run prompts on a schedule](https://code.claude.com/docs/en/scheduled-tasks)
- **Codex app automations:** Documented as standalone, with a new chat for each run, or inside a chat, where each run uses that chat's context. [Automations](https://developers.openai.com/codex/app/automations)
- **Qwen Code:** `/loop` is documented to fire only while the session is idle, with a seven-day expiry by default. [Scheduled tasks](https://qwenlm.github.io/qwen-code-docs/en/users/features/scheduled-tasks/)
- **Hermes Agent:** `/loop` is documented with `--times N`, a `LOOP_COMPLETE` reply to stop, and a self-paced mode that backs off from one minute towards fifteen while replies stay the same. [Recurring loops](https://hermesagent.com/docs/user-guide/features/loops)
- **Gemini CLI:** Its GitHub Action is documented to run workflows on a schedule, such as nightly issue triage. [run-gemini-cli](https://github.com/google-github-actions/run-gemini-cli)

This version differs by design. It has no cron syntax and nothing survives a restart, because the caller owns the scheduler.
