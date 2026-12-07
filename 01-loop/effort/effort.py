# effort - turn one effort level (off, fast, low, medium, high) into the request fields for your server.
#
#   settings = effort("low", "llama.cpp", max_output=2048)
#   body = {"model": "my-model", "messages": messages, **settings["fields"]}   # then send it
#   check_reply(reply)                    # raises if the thinking left no answer
#
# server: openai, llama.cpp, vllm, ollama or lmstudio. Returns {"fields", "thinking", "thinking_budget", "clamped"}.
# Independent reference code. Not the source of any product.

LEVELS = ("off", "fast", "low", "medium", "high")
SERVERS = ("openai", "llama.cpp", "vllm", "ollama", "lmstudio")
MODES = ("none", "optional", "always")
BUDGETS = {"low": 1024, "medium": 4096, "high": 16384}  # rule: allow R6 because this table is only read
NO_ANSWER = (
    "check_reply: the reply reached the output limit before any answer was written. The model probably "
    "spent it all on thinking: use a lower level, \"off\" or \"fast\", or raise max_output"
)
CUT_SHORT = "check_reply: the answer was cut off at the output limit after the thinking. Raise max_output"
STOPPED = "check_reply: the model stopped after its thinking without writing an answer. Try again with \"off\""


class EffortError(Exception):
    pass


def effort(level, server, max_output, answer_tokens=1024, thinking_mode="optional"):
    # 1. Check every argument, so a typo never becomes a silent default.
    if level not in LEVELS:
        raise EffortError("effort: unknown level \"%s\"; use off, fast, low, medium or high" % level)
    if server not in SERVERS:
        raise EffortError("effort: unknown server \"%s\"; use openai, llama.cpp, vllm, ollama or lmstudio" % server)
    if thinking_mode not in MODES:
        raise EffortError("effort: unknown thinking_mode \"%s\"; use none, optional or always" % thinking_mode)
    if not isinstance(max_output, int) or max_output < 1:
        raise EffortError("effort: max_output must be a whole number, 1 or more")
    if not isinstance(answer_tokens, int) or answer_tokens < 1:
        raise EffortError("effort: answer_tokens must be a whole number, 1 or more")
    if answer_tokens > max_output:
        raise EffortError("effort: answer_tokens (%d) is more than max_output (%d), so the answer cannot fit"
                          % (answer_tokens, max_output))

    # 2. Decide whether the model thinks, and at which level.
    if level == "off" and thinking_mode == "always":
        raise EffortError("effort: this model always thinks, so \"off\" cannot be honoured; use \"fast\"")
    thinking = thinking_mode == "always" or (thinking_mode == "optional" and level not in ("off", "fast"))
    named = "low" if level in ("off", "fast") else level  # fast on a model that must think: the lowest level

    # 3. Size the thinking budget from the room left after the answer.
    budget, clamped = 0, False
    if thinking:
        room = max_output - answer_tokens
        if room < 1:
            raise EffortError("effort: no room to think, because max_output (%d) leaves nothing after answer_tokens "
                              "(%d). Raise max_output, or use \"off\" or \"fast\"" % (max_output, answer_tokens))
        budget, clamped = min(BUDGETS[named], room), room < BUDGETS[named]

    # 4. Write the fields this server reads. A model with no thinking mode gets only the output limit.
    fields = {}
    if thinking_mode != "none":
        fields = server_fields(server, thinking, named, budget)
    fields["max_completion_tokens" if server == "openai" else "max_tokens"] = max_output
    return {"fields": fields, "thinking": thinking, "thinking_budget": budget, "clamped": clamped}


def server_fields(server, thinking, named, budget):
    # The thinking switches each server documents; see README for which are tested.
    if server in ("openai", "ollama", "lmstudio"):
        return {"reasoning_effort": named if thinking else "none"}
    fields = {"chat_template_kwargs": {"enable_thinking": thinking}}
    if thinking:
        fields["reasoning_effort"] = named
    if server == "llama.cpp":  # 0 when off: the template switch and the budget together, as tested here
        fields["reasoning_budget_tokens"] = budget
    elif thinking:
        fields["thinking_token_budget"] = budget
    return fields


def check_reply(reply):
    # 5. Catch the reply a thinking model leaves when it runs out of room. Raises; returns nothing.
    message = reply["message"]
    text = message.get("content", "").strip()
    unclosed = text.startswith("<think>") and "</think>" not in text  # cut off mid-thought, tags in the text
    answered = bool((text and not unclosed) or message.get("tool_calls"))
    reasoning = unclosed or bool((reply.get("reasoning") or "").strip())
    if reply.get("finish_reason") == "length":
        if not answered:
            raise EffortError(NO_ANSWER)  # thinking used the whole output; servers that hide it look the same
        if reasoning:
            raise EffortError(CUT_SHORT)
    if not answered and reasoning:
        raise EffortError(STOPPED)
