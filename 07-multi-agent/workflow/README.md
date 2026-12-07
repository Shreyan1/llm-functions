# workflow

`workflow` runs a fixed, caller-written list of steps in order, each as a fresh model task that can use earlier steps' results by name.

Known as: workflow (Claude Code), subrecipes (Goose), prompt chaining, agent pipeline.

## What it does

Some jobs have a shape you know in advance, such as find the bug, fix it, then check the fix. `workflow` takes that shape as a list of steps, each with a `name` and a `task` in plain words. A task can include an earlier step's result by writing its name in braces, such as `{find}`. The steps run in order, each as ==its own fresh model task== through a `run_step` function you pass in, usually a `subagent`.

A step marked `"check": true` must answer PASS or FAIL. A failed check stops the run, and the result says where it stopped and why. For example:

```
find     "Read settings.txt and report the timeout."           -> "The timeout is 90."
verify   "Claim: {find} Is the timeout above 120?"  (check)    -> "FAIL: 90 is below 120."
ship     "Say done."                                           -> not run
report   Stopped at step 2 of 3 ("verify") because the check failed. Steps not run: ship.
```

## The problem

Left to the main model, which decides turn by turn what to do next, a multi-step job goes wrong on small local models in predictable ways:

- **Steps get skipped:** The model forgets the plan halfway, or declares success without running the check, because the plan lives only in its context.
- **One window fills up:** Every file read for step 1 is still in the conversation during step 4, so a 16,000-token window runs out early.
- **Mistakes surface late:** A typo in the plan is found only after several model calls have been spent.

## Flowchart

The whole function at a glance. The plan is checked once at the top, and every stop after that returns the results so far.

```flowchart
start: WORKFLOW(steps, run_step)
if: Plan breaks a rule? | yes: end: Error naming the step and the rule
loop:
if: More steps? | no: exit
step: Replace each {name} with that step's result, clipped
if: A check step? | yes: step: Ask for PASS or FAIL first
step: Run the task as a fresh model task with run_step
if: Runner failed or answer blank? | yes: end: Stop with step_error and a report
step: Keep the answer for later steps
if: Check failed or unclear? | yes: end: Stop with the check's words in the report
again:
end: Return every result and "done"
```

## Algorithm

The same path in words. Step 1 happens once, before any model call, and steps 2 to 6 repeat for each step of the plan.

1. **Check the plan:** Reject bad limits, a missing or duplicate name, a blank task, and any `{name}` that is unknown, the step itself or a later step, so a bad plan never runs half-way. {lines 1-8}
2. **Fill in:** Replace each `{name}` with that step's answer, clipped to `max_carry_chars`, so no task grows without limit. {line 11}
3. **Mark checks:** For a check step, add a note asking for PASS or FAIL at the start of the reply. {line 12}
4. **Run:** Call `run_step` with the name and the filled-in task. If it fails or returns only whitespace, stop, because a blank answer would reach later steps as if it were a result. {lines 13-14}
5. **Keep:** Record the answer under the step's name, with a verdict for checks. {lines 15-16}
6. **Judge:** Read PASS or FAIL from the first word, or else the last. A FAIL stops the run, and so does a reply with neither. {lines 17-18, 20-23}
7. **Report:** Return every result, why the run ended, where it stopped and a short report. {lines 19, 24-26}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
WORKFLOW(steps, run_step, max_steps, max_carry_chars)
 1  if max_steps < 1 or max_carry_chars < 1 then error
 2  if steps is empty or length(steps) > max_steps then error
 3  for each step in steps do
 4      if step lacks a valid name, a non-blank task or a boolean check then error
 5      if step.name was seen before then error
 6  for i ← 1 to length(steps) do
 7      for each {ref} in steps[i].task do
 8          if ref is no step's name, or is step i or later then error   ▷ no cycles
 9  results ← [ ]; texts ← empty map
10  for i ← 1 to length(steps) do
11      task ← steps[i].task with each {ref} ← CLIP(texts[ref], max_carry_chars)
12      if steps[i].check then task ← task + CHECK_NOTE
13      text ← trimmed run_step(steps[i].name, task)
14      if run_step failed or text is blank then return STOP(i, "step_error")
15      verdict ← VERDICT(text) if steps[i].check, else none
16      results ← results + [(steps[i].name, text, verdict)]; texts[name] ← text
17      if verdict = "fail" then return STOP(i, "check_failed")
18      if verdict = "unclear" then return STOP(i, "check_unclear")
19  return results, "done", stopped_at ← none, "All steps ran."
VERDICT(text)
20  for each word in (first word of text, last word of text) do
21      w ← the ASCII letters of word, in lower case      ▷ "**PASS**:" → "pass"
22      if w = "pass" or w = "fail" then return w
23  return "unclear"
STOP(i, stop_reason)
24  report ← where it stopped, WHY[stop_reason], names of the steps after i
25  if stop_reason is a check's then report ← report + CLIP(the check's text)
26  return results, stop_reason, stopped_at ← steps[i].name, report
```

A placeholder holds only letters, digits, `_` or `-`, such as `{find}`, so other braces, such as `{ "a": 1 }`, stay as plain text.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Why a fixed list and not a graph of steps?** The list order is the whole schedule. ==A step may use only the results of steps before it==, so a cycle cannot happen and needs no detection (pseudocode line 8). A graph engine needs ordering, cycle checks and rules for failed branches. Fan-out over many items belongs in `batch`, and loops or branches in your own code around `workflow`.
- **How do results move between steps?** Only through `{name}`, clipped to `max_carry_chars` (4,000 by default). Each step starts fresh and sees nothing else, so a small model gets only what its task needs. The full answers stay in `results`.
- **Why plain `{name}` and not a template engine?** Substitution is one pass in code, with no escapes, filters or conditions. An unknown name is an error rather than empty text, because an empty gap reads like a real result. The cost is that a task cannot contain a literal `{word}` made of name characters.
- **How is a check read?** The first word, else the last, must be PASS or FAIL once markdown is stripped. Anything else stops the run as `check_unclear`, because a check that cannot be read must not wave the run through.
- **Why return runner failures instead of raising?** The results of earlier steps are worth keeping. Mistakes in the plan itself still raise, before any model call.

## Use it

Pass a `run_step` that runs one task. This one runs each step as a `subagent`, and fails the step when the subagent gives no answer.

```python
import json
from llm import make_llm                  # 00-start-here/client/llm.py
from subagent import subagent             # 07-multi-agent/subagent
from workflow import workflow             # read_tools, run_tools: your helper's tools and runner
llm = make_llm("http://localhost:8080/v1", "my-model")
def run_step(name, task):
    out = subagent(json.dumps({"task": task}), llm, read_tools, run_tools, max_turns=6)
    if out["stop_reason"] not in ("done", "max_turns"):
        raise RuntimeError(out["text"])
    return out["text"]
plan = [{"name": "find", "task": "Find the port setting."}, {"name": "check", "task": "Check: {find}", "check": True}]
print(workflow(plan, run_step)["report"])
```

## Code

The same function in three languages. Each file is complete on its own, so copy one, pass in your plan and your step runner, and call it.

{{code}}

## On local models

Small models on your own machine fail in ways large hosted ones rarely do. These are the failures this function was written around.

- **Reasoning before the verdict:** Many small models explain first and end with `Verdict: PASS`. The last word is read when the first is not a verdict (pseudocode line 20).
- **Markdown around the verdict:** `**FAIL**:` and `Pass.` are read as FAIL and PASS, because only the letters count (pseudocode line 21).
- **A hedged answer:** "It probably counts" is neither, so the run stops as `check_unclear`, quoting the reply.
- **An empty answer:** A blank step result stops the run instead of reaching the next task (pseudocode line 14).
- **A small window:** On a 16,000-token model, lower `max_carry_chars` to about 2,000, so a step that uses several results still fits.

## How it was tested

{{verified}}

## In real tools

Five tools with multi-step pipelines, and what their public docs say. Nothing here is copied from them.

- **Claude Code:** Dynamic workflows are documented as a JavaScript script that starts subagents with `agent()`, `pipeline()` and `parallel()`, keeps intermediate results in script variables, and allows 1,000 `agent()` calls per run. [Workflows](https://code.claude.com/docs/en/workflows)
- **Codex:** `codex exec` is documented as printing only the final message to standard output, for piping. For a two-stage pipeline the docs show `codex exec resume --last`, which continues the same session. [Non-interactive mode](https://learn.chatgpt.com/docs/non-interactive-mode)
- **Goose:** Subrecipes are documented as running in isolated sessions, with `{{ parameter_name }}` templates, and not nesting. [Subrecipes](https://goose-docs.ai/docs/guides/recipes/subrecipes)
- **Gemini CLI:** Custom commands are documented as one prompt template, with `{{args}}` replaced by the user's text and `!{...}` by shell output. [Custom commands](https://geminicli.com/docs/cli/custom-commands/)
- **opencode:** Commands are documented as templates with `$ARGUMENTS`, `$1` and `$2`, where missing positions become empty strings. [Commands](https://opencode.ai/docs/commands/)
