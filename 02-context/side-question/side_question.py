# side_question - answer a quick question about a conversation without changing it.
#
#   answer = side_question(messages, llm, "Which file did we change first?")
#   answer = side_question(messages, llm, "What was the port?", tools=agent_tools)
#
# messages: OpenAI-style chat messages, in any state. llm(messages, tools) -> {"message": {...}}.
# Returns the answer string. Nothing is appended anywhere; `tools` is only passed through.
# Independent reference code. Not the source of any product.

REQUEST = """This is a side question about the conversation above. It is not part of the task.
Answer it briefly, using only what is in the conversation above.
Do not continue the task and do not call any tools.
If the conversation does not contain the answer, say so.

Question: """
PLACEHOLDER = "(still running)"  # result text for a tool call that has not finished
BRIDGE = "(working on it)"  # stands in for the reply an unanswered user message is waiting for


class SideQuestionError(Exception):
    pass


def side_question(messages, llm, question, tools=None):
    # 1. An empty question is an error.
    if not question.strip():
        raise SideQuestionError("side_question: the question is empty")

    # 2. Copy the conversation.
    request = list(messages)

    # 3. If the last assistant message is followed only by tool results, add a placeholder
    #    result for each call without one. Chat templates reject a call with no result.
    last = max((i for i, m in enumerate(request) if m["role"] == "assistant"), default=-1)
    tail = messages[last + 1:]
    if last >= 0 and all(m["role"] == "tool" for m in tail):
        done = {m.get("tool_call_id") for m in tail}
        for call in request[last].get("tool_calls") or []:
            if call["id"] not in done:
                request.append({"role": "tool", "tool_call_id": call["id"], "content": PLACEHOLDER})

    # 4. Never two user messages in a row: bridge after an unanswered user message.
    if request and request[-1]["role"] == "user":
        request.append({"role": "assistant", "content": BRIDGE})

    # 5. Add the question inside the instruction.
    request.append({"role": "user", "content": REQUEST + question})

    # 6. Ask once. `tools` goes through unchanged; the instruction forbids using them.
    message = llm(request, tools)["message"]

    # 7. A tool call is never run. Text next to a call is still the answer; a call alone is an error.
    answer = message["content"].strip()
    if answer:
        return answer
    if message.get("tool_calls"):
        name = message["tool_calls"][0]["function"]["name"]
        raise SideQuestionError("side_question: the model called the tool " + name + " instead of answering")
    raise SideQuestionError("side_question: the model returned an empty answer")
