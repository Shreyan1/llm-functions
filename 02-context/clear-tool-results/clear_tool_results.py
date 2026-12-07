# clear_tool_results: free context by replacing old tool output with a short note. No model call.
#     out = clear_tool_results(messages)
#     out = clear_tool_results(messages, keep_recent=5, min_batch_chars=20000)
#     messages = out["messages"]    # also out["cleared"] and out["chars_freed"]
# Takes OpenAI-style messages; returns a new list in the same order, only old tool content changes.
# Independent reference code. Not the source of any product.

START = "[Old output of "
END = "Call the tool again if you need it.]"


def clear_tool_results(messages, keep_recent=3, min_chars=200, min_batch_chars=2000,
                       exclude_tools=(), max_args_chars=80):
    # 1. Protect the last keep_recent tool messages, and every result in a batch the model has not
    #    answered yet (tool messages at the very end): it is still using them.
    batch = 0
    while batch < len(messages) and messages[-1 - batch]["role"] == "tool":
        batch += 1
    protected_from = sum(m["role"] == "tool" for m in messages) - max(keep_recent, batch)
    calls = {}  # tool_call id -> (name, arguments); a call always comes before its result
    result, freed, cleared, seen = [], 0, 0, 0
    for m in messages:
        # 2. Remember each call, then look at each tool result once.
        for call in m.get("tool_calls") or []:
            calls[call["id"]] = (call["function"]["name"], call["function"]["arguments"])
        result.append(m)
        if m["role"] != "tool":
            continue
        seen += 1
        content = m.get("content") or ""
        if seen > protected_from or len(content) < min_chars:
            continue
        if content.startswith(START) and content.endswith(END):
            continue  # already cleared, so a second run changes nothing
        name, args = calls.get(m.get("tool_call_id"), ("unknown", ""))
        if name in exclude_tools:
            continue
        # 3. Build the note. Long arguments are left out so it never becomes a new big message.
        where = name + (" (arguments " + args + ")" if args and len(args) <= max_args_chars else "")
        note = START + where + " cleared to save space: " + format(len(content), ",") + " characters. " + END
        if len(note) >= len(content):
            continue  # clearing would not save anything
        result[-1] = {**m, "content": note}
        freed += len(content) - len(note)
        cleared += 1
    # 4. Batch rule: an edited old message makes the server reprocess everything after it
    #    (prompt cache miss), so do nothing until the saving is worth that.
    if freed < min_batch_chars or cleared == 0:
        return {"messages": list(messages), "cleared": 0, "chars_freed": 0}
    return {"messages": result, "cleared": cleared, "chars_freed": freed}
