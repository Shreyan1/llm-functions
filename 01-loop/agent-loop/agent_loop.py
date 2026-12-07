# agent_loop - call the model, run the tools it asks for, repeat until it is done.
#
#   out = agent_loop(messages, llm, tools, run_tools, max_turns=20)
#   print(out["stop_reason"], out["messages"][-1]["content"])
#   messages = out["messages"]          # always valid to send to a model again
#
# llm(messages, tools) -> {"message", "finish_reason"}. run_tools(assistant_message) -> one tool message per call.
# before_turn(messages) -> messages runs before every model call. Returns {"messages", "stop_reason", "turns"}.
# Independent reference code. Not the source of any product.

REPEAT_NOTE = (
    "Not run: you made this exact call in your previous turn and its result is above. "
    "Use that result, try something different, or give your final answer."
)
STUCK_NOTE = "Not run: the same call was repeated again, so the loop stopped."
EMPTY_NUDGE = "Your last reply was empty. Continue the task, or give your final answer."
RUNNER_FAILED = "Not run: the tool runner failed: "


def agent_loop(messages, llm, tools, run_tools, max_turns=20, before_turn=None):
    convo, turns = list(messages), 0
    last_calls, repeats = None, 0  # the previous turn's (name, arguments) pairs; repeats in a row
    saved = None  # the conversation before an empty-reply nudge, while one is pending

    # 1. Stop before calling the model if the turn budget is spent.
    while turns < max_turns:
        if before_turn is not None:
            convo = list(before_turn(convo))

        # 2. Call the model. Its errors propagate: the caller still has its own messages.
        reply = llm(convo, tools or None)
        turns += 1
        message = reply["message"]
        calls = message.get("tool_calls") or []
        content = message.get("content") or ""

        # 3. Cut off by the output limit: the call arguments are likely incomplete, so keep only the text.
        if reply.get("finish_reason") == "length":
            return finish(convo + [{"role": "assistant", "content": content}], "length", turns)

        # 4. Empty reply (often a thinking model that put everything into its reasoning).
        #    Nudge once; on a second empty reply stop and drop the nudge again.
        if not calls and not content.strip():
            if saved is not None:
                return finish(saved, "empty", turns)
            saved = convo
            convo = with_nudge(convo)
            continue
        saved = None

        # 5. No tool calls: this is the final answer.
        convo.append(message)
        if not calls:
            return finish(convo, "done", turns)

        # 6. The same calls as last turn: answer with a note instead of running them; stop on the second repeat.
        signature = [(c["function"]["name"], c["function"]["arguments"]) for c in calls]
        repeats = repeats + 1 if signature == last_calls else 0
        last_calls = signature
        if repeats == 2:
            return finish(convo + notes_for(calls, STUCK_NOTE), "stuck", turns)
        if repeats == 1:
            convo += notes_for(calls, REPEAT_NOTE)
            continue

        # 7. Run the tools. If the runner fails, answer every call with the error so the conversation stays valid.
        results, error = run_checked(run_tools, message, calls)
        if error is not None:
            return tool_failed(convo, calls, error, turns)
        convo += results

    return finish(convo, "max_turns", turns)


def finish(convo, stop_reason, turns):
    return {"messages": convo, "stop_reason": stop_reason, "turns": turns}


def notes_for(calls, text):
    # One tool result per call, so every call has its answer.
    return [{"role": "tool", "tool_call_id": c["id"], "content": text} for c in calls]


def with_nudge(convo):
    # Some chat templates reject two user messages in a row, so extend a last user message.
    if convo and convo[-1]["role"] == "user":
        last = convo[-1]
        return convo[:-1] + [dict(last, content=(last.get("content") or "") + "\n\n" + EMPTY_NUDGE)]
    return convo + [{"role": "user", "content": EMPTY_NUDGE}]


def run_checked(run_tools, message, calls):
    # Returns (results, None), or (None, error text) if the runner raised or returned the wrong number of results.
    try:
        results = list(run_tools(message))
    except Exception as e:
        return None, str(e)
    if len(results) != len(calls):
        return None, ("agent_loop: run_tools must return one tool message per tool call (got %d, expected %d)"
                      % (len(results), len(calls)))
    return results, None


def tool_failed(convo, calls, error, turns):
    # The runner failed: answer every call with the error, so the conversation stays valid.
    out = finish(convo + notes_for(calls, RUNNER_FAILED + error), "tool_error", turns)
    out["error"] = error
    return out
