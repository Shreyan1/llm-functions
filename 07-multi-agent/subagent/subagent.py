# subagent - hand a self-contained task to a fresh conversation with its own tools; return only its answer.
#
#   tools = main_tools + [subagent_tool(helper_tools)]          # what the main model sees
#   out = subagent(call["function"]["arguments"], llm, helper_tools, run_tools, max_turns=10)
#   messages.append({"role": "tool", "tool_call_id": call["id"], "content": out["text"]})
#
# run_tools(assistant_message) -> one tool message per call. Returns {"text", "stop_reason", "turns", "messages"}.
# Independent reference code. Not the source of any product.

import json

NAME = "subagent"
SYSTEM = (
    "You are a helper working on one task for another AI assistant. You cannot see its conversation "
    "and you cannot ask it or the user anything, so work from the task and your tools alone. "
    "When you are done, reply with your final answer as plain text and call no more tools. "
    "That reply is all the other assistant will see, so include every fact it needs, such as file paths, "
    "names, numbers and what you could not find. Keep it under 300 words."
)
WRAP_UP = "You have reached your turn limit and have no tools left. Reply now with your final answer: " \
          "what you found, and what is still unknown."
REPEAT_NOTE = (
    "Not run: you made this exact call in your previous turn and its result is above. "
    "Use that result, try something different, or give your final answer."
)
STUCK_NOTE = "Not run: the same call was repeated again, so the loop stopped."
EMPTY_NUDGE = "Your last reply was empty. Continue the task, or give your final answer."
RUNNER_FAILED = "Not run: the tool runner failed: "
NO_NESTING = "Not run: a subagent cannot start another subagent. Do the work yourself with the tools you have."
TASK_NAMES = ("task", "prompt", "message", "description")  # what other tools call the task
BAD_ARGUMENTS = (
    'subagent: the arguments must be a JSON object with a "task" string saying what to do, '
    'such as {"task": "Find where the port is set and report the file and line."}'
)
PARTIAL = "[The subagent ran out of turns, so this answer may be incomplete.]\n\n"
CUT_OFF = "[The subagent's answer was cut off at its output limit.]\n\n"
NO_ANSWER = "The subagent stopped without an answer because "
WHY = {  # rule: allow R6 because this table is only read. Why a subagent gave no answer
    "max_turns": "it reached its turn limit",
    "length": "its reply was cut off at its output limit",
    "empty": "it gave two empty replies in a row",
    "stuck": "it repeated the same tool call three turns running",
    "tool_error": "its tool runner failed: ",
}


class SubagentError(Exception):
    pass


def subagent_tool(tools):
    names = ", ".join(t["function"]["name"] for t in tools if t["function"]["name"] != NAME) or "none"
    description = (
        "Hand a self-contained task to a helper that starts fresh: it cannot see this conversation. "
        "Use it for searches and investigations whose output you do not need to read in full. "
        "Write the task so it can be done without this conversation: what to find or do, which files "
        "or names matter, and what to report back. You get only the helper's final answer. "
        "The helper cannot start helpers of its own. Its tools: " + names + "."
    )
    task = {"type": "string", "description": "The whole task, with everything the helper needs."}
    parameters = {"type": "object", "properties": {"task": task}, "required": ["task"]}
    return {"type": "function", "function": {"name": NAME, "description": description, "parameters": parameters}}


def subagent(arguments, llm, tools, run_tools, system=SYSTEM, max_turns=10, max_answer_chars=4000):
    if max_turns < 1:
        raise SubagentError("subagent: max_turns must be 1 or more")
    if max_answer_chars < 1:
        raise SubagentError("subagent: max_answer_chars must be 1 or more")
    # 1. Read the task. A bad call is the main model's mistake, so the reply tells it how to fix it.
    task = read_task(arguments)
    if not task:
        return {"text": BAD_ARGUMENTS, "stop_reason": "bad_arguments", "turns": 0, "messages": []}

    # 2. A fresh conversation: no parent history, and no subagent tool, so it cannot start another.
    tools = [t for t in tools if t["function"]["name"] != NAME]
    convo = [{"role": "system", "content": system}, {"role": "user", "content": task}]
    return run_loop(convo, llm, tools, run_tools, max_turns, max_answer_chars)


def run_loop(convo, llm, tools, run_tools, max_turns, cap):
    names = [t["function"]["name"] for t in tools]
    turns, last_calls, repeats, saved = 0, None, 0, None
    # 3. The loop of 01-loop/agent-loop, one model call per turn, keeping the last turn for step 6.
    while turns < max_turns - 1:
        reply = llm(convo, tools or None)
        turns += 1
        message = reply["message"]
        calls = message.get("tool_calls") or []
        content = (message.get("content") or "").strip()
        if reply.get("finish_reason") == "length":  # calls may be cut in half, so keep only the text
            return finish(convo + [{"role": "assistant", "content": content}], "length", turns, content, cap)
        if not calls and not content:  # nudge once; on a second empty reply, stop and drop the nudge
            if saved is not None:
                return finish(saved, "empty", turns, "", cap)
            saved, convo = convo, with_user_note(convo, EMPTY_NUDGE)
            continue
        saved = None
        convo = convo + [message]
        if not calls:
            return finish(convo, "done", turns, content, cap)

        # 4. The same calls as last turn: a note instead of running them; stop on the second repeat.
        signature = [(c["function"]["name"], c["function"]["arguments"]) for c in calls]
        repeats = repeats + 1 if signature == last_calls else 0
        last_calls = signature
        if repeats == 2:
            return finish(convo + notes_for(calls, STUCK_NOTE), "stuck", turns, "", cap)
        if repeats == 1:
            convo = convo + notes_for(calls, REPEAT_NOTE)
            continue

        # 5. Run only the tools this subagent was given; answer any other call with a note.
        results, error = run_allowed(run_tools, message, calls, names)
        if error is not None:
            return finish(convo + notes_for(calls, RUNNER_FAILED + error), "tool_error", turns, "", cap, error)
        convo = convo + results

    return last_turn(convo, llm, turns, cap)


def last_turn(convo, llm, turns, cap):
    # 6. The last turn has no tools, so the model must answer. After some work, say why.
    if turns > 0:
        convo = with_user_note(convo, WRAP_UP)
    reply = llm(convo, None)
    content = (reply["message"].get("content") or "").strip()  # a call made without tools is never run
    convo = convo + [{"role": "assistant", "content": content}]
    stop_reason = "length" if reply.get("finish_reason") == "length" else \
        "done" if turns == 0 and content else "max_turns"
    return finish(convo, stop_reason, turns + 1, content, cap)


def read_task(arguments):
    # The task text, or "" when there is none. Small models often use another tool's name for it.
    try:
        args = json.loads(arguments)
    except ValueError:
        return ""
    if not isinstance(args, dict):
        return ""
    for name in TASK_NAMES:
        if isinstance(args.get(name), str) and args[name].strip():
            return args[name].strip()
    return ""


def finish(convo, stop_reason, turns, answer, cap, error=""):
    # The text for the main model: the answer (clipped, marked if partial), or why there is none.
    if not answer:
        text = NO_ANSWER + WHY[stop_reason] + error + ". Do the task another way, or hand over a smaller one."
        return {"text": text, "stop_reason": stop_reason, "turns": turns, "messages": convo}
    if len(answer) > cap:  # the answer goes into the main conversation, so its size is bounded
        answer = answer[:cap] + "\n[... %d more characters not shown]" % (len(answer) - cap)
    mark = PARTIAL if stop_reason == "max_turns" else CUT_OFF if stop_reason == "length" else ""
    return {"text": mark + answer, "stop_reason": stop_reason, "turns": turns, "messages": convo}


def notes_for(calls, text):
    # One tool result per call, so every call has its answer.
    return [{"role": "tool", "tool_call_id": c["id"], "content": text} for c in calls]


def with_user_note(convo, note):
    # Some chat templates reject two user messages in a row, so extend a last user message.
    if convo[-1]["role"] == "user":
        return convo[:-1] + [dict(convo[-1], content=convo[-1]["content"] + "\n\n" + note)]
    return convo + [{"role": "user", "content": note}]


def run_allowed(run_tools, message, calls, names):
    # Results in call order, or (None, error text) if the runner raised or returned the wrong number.
    allowed = [c for c in calls if c["function"]["name"] in names]
    results = []
    if allowed:
        try:
            results = list(run_tools(dict(message, tool_calls=allowed)))
        except Exception as e:
            return None, str(e)
        if len(results) != len(allowed):
            return None, ("subagent: run_tools must return one tool message per tool call (got %d, expected %d)"
                          % (len(results), len(allowed)))
    out, given = [], iter(results)
    for c in calls:
        if c["function"]["name"] in names:
            out.append(next(given))
        else:
            out.append({"role": "tool", "tool_call_id": c["id"], "content": not_available(c, names)})
    return out, None


def not_available(call, names):
    if call["function"]["name"] == NAME:
        return NO_NESTING
    return "Not run: there is no tool named " + call["function"]["name"] + " here. Tools you can use: " \
           + (", ".join(names) or "none") + "."
