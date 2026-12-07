# loop - run the same prompt again and again on an interval until it reports done or a limit is reached.
#
#   run = lambda text: agent_loop([{"role": "user", "content": text}], llm, tools, run_tools)["messages"][-1]["content"]
#   out = loop("Check whether the deploy finished.", run, time.monotonic, time.sleep, interval=300)
#   out = loop("Watch CI on PR 42.", run, time.monotonic, time.sleep, self_paced=True)   # the reply picks the delay
#
# run(text) -> reply text, raising on failure. now() -> seconds. sleep(seconds). Times are in seconds.
# Returns {"status", "runs", "failures", "reply", "error", "elapsed"}.
# Independent reference code. Not the source of any product.

FIRST = "This is the first run."
PREVIOUS = "The previous run replied:\n"
FAILED = "The previous run failed: "
DONE_RULE = (
    "When the task is finished, or there is nothing left to watch, end your reply with a line that says only %s."
)
PACE_RULE = (
    "Otherwise end your reply with a line that says WAIT and the number of seconds until the next run, "
    "a whole number from %d to %d, for example WAIT %d. Wait less while things are changing and longer while "
    "nothing is."
)
TRIM = " \t\r*_`."  # small models wrap a marker in bold or backticks, or end it with a full stop


class LoopError(Exception):
    pass


def loop(prompt, run, now, sleep, interval=300, min_interval=60, max_interval=3600, max_runs=100,
         max_seconds=86400, max_failures=3, done_marker="LOOP_DONE", self_paced=False, note_chars=600):
    # 1. Check the arguments, so a bad limit cannot make the loop run forever or not at all.
    if not prompt.strip():
        raise LoopError("loop: the prompt is empty")
    if not 1 <= min_interval <= interval <= max_interval:
        raise LoopError("loop: the intervals must satisfy 1 <= min_interval <= interval <= max_interval")
    if max_runs < 1 or max_seconds < 1 or max_failures < 1:
        raise LoopError("loop: max_runs, max_seconds and max_failures must be at least 1")
    marker = done_marker.strip(TRIM)
    if not marker or "\n" in marker:
        raise LoopError("loop: done_marker must be one line of text")
    if note_chars < 0:
        raise LoopError("loop: note_chars must be 0 or more")
    rules = DONE_RULE % marker
    if self_paced:
        rules += "\n" + PACE_RULE % (min_interval, max_interval, interval)
    start, runs, failures, streak = now(), 0, 0, 0
    note, reply, error = FIRST, "", ""

    while runs < max_runs:
        # 2. The same prompt each time, with only a clipped note about the previous run, never the history.
        text = "%s\n\n---\nThis is run %d of at most %d. %s\n\n%s" % (prompt, runs + 1, max_runs, note, rules)

        # 3. Run it. Runs never overlap, because the next one starts only after this one returns.
        runs += 1
        try:
            out = run(text)
        except Exception as e:
            out, error = None, str(e)
        if out is not None and not isinstance(out, str):
            raise LoopError("loop: run must return a string")
        if out is not None and not out.strip():
            out, error = None, "loop: run %d returned an empty reply" % runs  # thinking ate the output

        # 4. Read the result. Enough failures in a row stop the loop, and so does a reply with the done line.
        if out is None:
            failures, streak = failures + 1, streak + 1
            note = FAILED + clip(error, note_chars)
            if streak >= max_failures:
                return report("failed", runs, failures, reply, error, now() - start)
            wait = None
        else:
            reply, streak = out, 0
            done, wait, kept = read_reply(out, marker)
            if done:
                return report("done", runs, failures, reply, error, now() - start)
            note = PREVIOUS + (clip(kept, note_chars) or "(no text)")

        # 5. Pick the delay: the reply's WAIT clamped to the bounds when self-paced, else the interval.
        delay = min(max(wait, min_interval), max_interval) if self_paced and wait is not None else interval
        if runs >= max_runs:
            break
        # 6. Stop rather than sleep if the next run would start at or after the time limit.
        if now() - start + delay >= max_seconds:
            return report("max_time", runs, failures, reply, error, now() - start)
        sleep(delay)

    return report("max_runs", runs, failures, reply, error, now() - start)


def read_reply(reply, marker):
    # A control line is the whole line, so "I will say LOOP_DONE later" does not stop the loop.
    done, wait, kept = False, None, []
    for line in reply.split("\n"):
        bare = line.strip(TRIM)
        digits = bare[5:] if bare[:5].lower() == "wait " else ""
        if bare == marker:
            done = True
        elif 1 <= len(digits) <= 7 and digits.isascii() and digits.isdigit():
            wait = int(digits)  # strict: "WAIT 5m" or "WAIT soon" is ordinary text; the last good line decides
        else:
            kept.append(line)
    return done, wait, "\n".join(kept).strip()


def clip(text, limit):
    chars = list(text)
    if len(chars) <= limit:
        return text
    return "".join(chars[:limit]) + "\n[... %d more characters not shown]" % (len(chars) - limit)


def report(status, runs, failures, reply, error, elapsed):
    return {"status": status, "runs": runs, "failures": failures, "reply": reply, "error": error, "elapsed": elapsed}
