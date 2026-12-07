# headless - run one agent task with no person present: refuse what needs approval, enforce limits, report as JSON.
#
#   run_agent = lambda m, llm, run: agent_loop(m, llm, tools, run, max_turns=1000)
#   out = headless(messages, run_agent, llm, run_tools, permission, time.monotonic, max_turns=30, max_seconds=900)
#   print(json.dumps(out)); sys.exit(out["exit_code"])
#
# run_agent(messages, llm, run_tools) -> {"stop_reason", ...}. permission(name, arguments) -> "allow"|"ask"|"deny".
# Returns {"status", "exit_code", "final", "turns", "seconds", "refused", "error"}. on_event(event) gets each event.
# Independent reference code. Not the source of any product.

# The exit code for each status. 2 is left out because shells and argument parsers use it for bad usage.
# rule: allow R6 because this table is only read; headless never writes to it
EXIT_CODES = {"done": 0, "error": 1, "max_turns": 3, "timeout": 4, "blocked": 5, "incomplete": 6}
# rule: allow R6 because this table is only read; headless never writes to it
STOP_TEXT = {"max_turns": "the turn limit was reached", "timeout": "the time limit was reached",
             "blocked": "too many tool calls in a row were refused"}
ASK_REFUSAL = ("Not run: this call needs a person's approval, and no one is present to give it in this "
               "unattended run. Do not ask again. Try another way that needs no approval, "
               "or finish with what you have.")
DENY_REFUSAL = "Not run: this call is not allowed in this run. Try another way, or finish with what you have."
MAX_EVENT_CHARS = 200  # text and arguments in events and in the refused list are cut to this many characters


class HeadlessError(Exception):
    pass


def headless(messages, run_agent, llm, run_tools, permission, clock,
             max_turns=50, max_seconds=600, max_refusals=3, on_event=None):
    # 1. Reject arguments that would give a wrong result.
    if not messages:
        raise HeadlessError("headless: messages must not be empty")
    if max_turns < 1 or max_seconds <= 0 or max_refusals < 1:
        raise HeadlessError("headless: max_turns, max_seconds and max_refusals must be positive")
    emit = on_event or (lambda event: None)
    start = clock()
    state = {"turns": 0, "stop": None, "final": "", "refused": [], "in_a_row": 0}

    # 2. The model as the agent sees it: the limits are checked before every call, and each turn is an event.
    def guarded_llm(convo, tools=None):
        elapsed = clock() - start
        if state["stop"] is None and state["turns"] >= max_turns:
            state["stop"] = "max_turns"
        if state["stop"] is None and elapsed >= max_seconds:
            state["stop"] = "timeout"
        if state["stop"] is not None:
            raise HeadlessError("headless: stopped (" + state["stop"] + ")")
        reply = llm(convo, tools)
        state["turns"] += 1
        message = reply["message"]
        text = message.get("content") or ""
        if text.strip():
            state["final"] = text
        emit({"type": "turn", "turn": state["turns"], "seconds": int(elapsed), "text": clip(text),
              "tool_calls": len(message.get("tool_calls") or []), "finish_reason": reply.get("finish_reason")})
        return reply

    # 3. The tool runner as the agent sees it: "ask" and "deny" become refusals the model can read.
    def guarded_tools(message):
        return answer_calls(message, permission, run_tools, state, max_refusals, emit)

    # 4. Run the agent. An error from the model or the agent ends the run; it does not escape.
    out, error = None, None
    try:
        out = run_agent(list(messages), guarded_llm, guarded_tools)
    except Exception as e:
        error = str(e)

    # 5. Decide the status: a limit first, then an error, then what the agent reported.
    status, error = decide(state["stop"], out, error)

    # 6. One machine-readable report, also sent as the last event.
    report = {"status": status, "exit_code": EXIT_CODES[status], "final": state["final"], "turns": state["turns"],
              "seconds": int(clock() - start), "refused": state["refused"], "error": error}
    emit(dict({"type": "result"}, **report))
    return report


def answer_calls(message, permission, run_tools, state, max_refusals, emit):
    # Asks permission for each call, runs the allowed ones, and answers every call in the order it was made.
    allowed, answers = [], []
    for call in message["tool_calls"]:
        name, arguments = call["function"]["name"], call["function"]["arguments"]
        decision = permission(name, arguments)
        decision = decision if decision in ("allow", "ask") else "deny"  # anything unknown is refused
        emit({"type": "tool", "turn": state["turns"], "name": name, "arguments": clip(arguments),
              "decision": decision})
        if decision == "allow":
            state["in_a_row"] = 0
            allowed.append(call)
            answers.append(None)
            continue
        state["in_a_row"] += 1
        state["refused"].append({"name": name, "arguments": clip(arguments), "decision": decision})
        text = ASK_REFUSAL if decision == "ask" else DENY_REFUSAL
        answers.append({"role": "tool", "tool_call_id": call["id"], "content": text})
    if state["in_a_row"] >= max_refusals:
        state["stop"] = "blocked"  # the next model call stops the run, after these answers are in place
    results = list(run_tools(dict(message, tool_calls=allowed))) if allowed else []
    if len(results) != len(allowed):
        raise HeadlessError("headless: run_tools must return one tool message per call it is given")
    ran = iter(results)
    return [a if a is not None else next(ran) for a in answers]


def decide(stop, out, error):
    # Returns (status, error text or None).
    if stop is not None:
        return stop, STOP_TEXT[stop]
    if error is not None:
        return "error", error
    if not isinstance(out, dict) or not isinstance(out.get("stop_reason"), str):
        raise HeadlessError('headless: run_agent must return {"stop_reason": str}')
    if isinstance(out.get("error"), str):
        return "error", out["error"]
    if out["stop_reason"] == "done":
        return "done", None
    return "incomplete", "the agent stopped before finishing (" + out["stop_reason"] + ")"


def clip(text):
    chars = list(text)
    return text if len(chars) <= MAX_EVENT_CHARS else "".join(chars[:MAX_EVENT_CHARS]) + "..."
