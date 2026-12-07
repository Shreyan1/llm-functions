# workflow - run a fixed plan of steps in order, each a fresh model task that can use earlier results by name.
#
#   plan = [{"name": "find", "task": "Find where the port is set. Report the file and line."},
#           {"name": "verify", "task": "Check this claim by reading the file: {find}", "check": True}]
#   out = workflow(plan, run_step)        # run_step(name, task) -> the step's answer as text
#
# run_step raises to fail a step. Returns {"results", "stop_reason", "stopped_at", "report"}.
# Independent reference code. Not the source of any product.

NAME_CHARS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
CHECK_NOTE = (
    "\n\nThis step is a check. Start your reply with PASS or FAIL, "
    "then give the reason in one or two sentences."
)
DONE = "All steps ran."
WHY = {  # rule: allow R6 because this table is only read. Why the run stopped, for the report
    "check_failed": "the check failed",
    "check_unclear": "the check did not start or end with PASS or FAIL",
    "step_error": "the step failed: ",
}


class WorkflowError(Exception):
    pass


def workflow(steps, run_step, max_steps=10, max_carry_chars=4000):
    # 1. Check the whole plan before any step runs.
    check_plan(steps, max_steps, max_carry_chars)
    results, texts = [], {}  # texts: step name -> its full answer
    for i, step in enumerate(steps):
        # 2. Fill in earlier results by name, each clipped so no step's task grows without limit.
        task = fill(step["task"], texts, max_carry_chars)
        is_check = step.get("check") is True
        if is_check:
            task += CHECK_NOTE

        # 3. Run the step as its own fresh task. A failure stops the run; earlier results are kept.
        try:
            text = (run_step(step["name"], task) or "").strip()
        except Exception as e:
            return stop(steps, i, results, "step_error", str(e), max_carry_chars)
        if not text:  # a blank answer would be carried into later steps as if it were a result
            return stop(steps, i, results, "step_error", "it returned no text", max_carry_chars)
        verdict = read_verdict(text) if is_check else None
        results.append({"name": step["name"], "text": text, "verdict": verdict})
        texts[step["name"]] = text

        # 4. A check that fails, or gives no clear verdict, stops the run.
        if verdict == "fail":
            return stop(steps, i, results, "check_failed", "", max_carry_chars)
        if verdict == "unclear":
            return stop(steps, i, results, "check_unclear", "", max_carry_chars)
    return {"results": results, "stop_reason": "done", "stopped_at": None, "report": DONE}


def check_plan(steps, max_steps, max_carry_chars):
    # Every mistake in the plan is found here, so a bad plan never runs half-way.
    if max_steps < 1:
        raise WorkflowError("workflow: max_steps must be 1 or more")
    if max_carry_chars < 1:
        raise WorkflowError("workflow: max_carry_chars must be 1 or more")
    if not steps:
        raise WorkflowError("workflow: the plan has no steps")
    if len(steps) > max_steps:
        raise WorkflowError("workflow: the plan has %d steps, more than max_steps (%d)" % (len(steps), max_steps))
    where = {}  # step name -> its index
    for i, step in enumerate(steps):
        at = "workflow: step %d" % (i + 1)
        if not isinstance(step, dict) or not isinstance(step.get("name"), str) or not isinstance(step.get("task"), str):
            raise WorkflowError(at + ' must be an object with a "name" string and a "task" string')
        name = step["name"]
        if not name or any(c not in NAME_CHARS for c in name):
            raise WorkflowError(at + ' name "%s" may use only letters, digits, _ and -' % name)
        if not step["task"].strip():
            raise WorkflowError(at + ' ("%s") has a blank task' % name)
        if step.get("check") is not None and not isinstance(step["check"], bool):
            raise WorkflowError(at + ' ("%s") "check" must be true or false' % name)
        if name in where:
            raise WorkflowError('workflow: two steps are named "%s"' % name)
        where[name] = i
    # Steps run in list order and may only use results from before them, so a cycle cannot occur.
    for i, step in enumerate(steps):
        at = 'workflow: step %d ("%s") refers to {' % (i + 1, step["name"])
        for _, _, ref in references(step["task"]):
            if ref not in where:
                raise WorkflowError(at + ref + "}, but no step has that name")
            if where[ref] == i:
                raise WorkflowError(at + ref + "}, its own result")
            if where[ref] > i:
                raise WorkflowError(at + ref + "}, a later step. A step can use only the results of steps before it")


def references(task):
    # (start, end, name) of each {name} in the task. Braces around anything else are plain text.
    found, i = [], 0
    while i < len(task):
        start = task.find("{", i)
        end = task.find("}", start + 1) if start >= 0 else -1
        if end < 0:
            break
        name = task[start + 1:end]
        if name and all(c in NAME_CHARS for c in name):
            found.append((start, end + 1, name))
            i = end + 1
        else:
            i = start + 1  # "{a {b}": the name may start at a later brace
    return found


def fill(task, texts, cap):
    # The task with each {name} replaced by that step's answer, clipped to cap characters.
    parts, last = [], 0
    for start, end, name in references(task):
        parts += [task[last:start], clip(texts[name], cap)]
        last = end
    return "".join(parts) + task[last:]


def clip(text, cap):
    if len(text) <= cap:
        return text
    return text[:cap] + "\n[... %d more characters not shown]" % (len(text) - cap)


def read_verdict(text):
    # "pass" or "fail" from the first word, else from the last word; small models often reason first.
    words = text.split()
    for word in (words[0], words[-1]):
        letters = "".join(c for c in word if c.isascii() and c.isalpha()).lower()  # "**PASS**:" -> "pass"
        if letters in ("pass", "fail"):
            return letters
    return "unclear"


def stop(steps, i, results, stop_reason, error, cap):
    # The result when a step stops the run: what ran, where it stopped, and why, in one report.
    name = steps[i]["name"]
    not_run = ", ".join(s["name"] for s in steps[i + 1:]) or "none"
    report = 'Stopped at step %d of %d ("%s") because %s%s. Steps not run: %s.' % (
        i + 1, len(steps), name, WHY[stop_reason], error.rstrip("."), not_run)
    if stop_reason != "step_error":
        report += "\n\nThe check said:\n" + clip(results[-1]["text"], cap)
    return {"results": results, "stop_reason": stop_reason, "stopped_at": name, "report": report}
