# auto_compact - before each model call, compact the conversation if it no longer fits.
#
#   summarise = lambda m, k: compact(m, llm, keep_last=k)    # compact from 02-context/compact
#   out = auto_compact(messages, summarise, 16000, usage=reply["usage"], usage_messages=sent)
#   messages = out["messages"]                               # unchanged when out["compacted"] is False
#
# usage_messages: how many messages the request that produced `usage` held.
# Returns {"messages", "compacted", "tokens_before", "tokens_after"}; the input is not changed.
# Independent reference code. Not the source of any product.

OVERHEAD = 4  # tokens a chat template adds around each message (role markers)
CONTINUE = "Continue the task from where you left off."


class AutoCompactError(Exception):
    pass


def estimate(m):
    # ceil(UTF-8 bytes / 4) of everything the model reads, plus the overhead.
    size = len((m.get("content") or "").encode("utf-8"))
    for call in m.get("tool_calls") or []:
        size += len(call["function"]["name"].encode("utf-8")) + len(call["function"]["arguments"].encode("utf-8"))
    return OVERHEAD + (size + 3) // 4


def auto_compact(messages, compact, context_window, reserve_output=2048, trigger_tokens=None,
                 usage=None, usage_messages=0):
    # 1. Trigger: the prompt size above which we compact, 90% of the room by default.
    room = context_window - reserve_output
    if room <= 0:
        raise AutoCompactError("auto_compact: reserve_output must be smaller than context_window")
    trigger = min(room * 9 // 10 if trigger_tokens is None else trigger_tokens, room)

    # 2. Measure. Trust the server's count for the messages it saw, estimate the rest.
    #    `hidden` is what the estimate missed (tool definitions, template, tokenizer).
    sizes = [estimate(m) for m in messages]
    before, hidden = sum(sizes), 0
    reported = (usage or {}).get("prompt_tokens")
    # More counted messages than we have means the count is stale (compacted since).
    if isinstance(reported, int) and 0 < usage_messages <= len(messages):
        hidden = max(0, reported - sum(sizes[:usage_messages]))
        before = reported + sum(sizes[usage_messages:])
    if before <= trigger:
        return {"messages": list(messages), "compacted": False, "tokens_before": before, "tokens_after": before}

    # 3. Tail kept word for word: from the last user message on, at most a quarter of the trigger.
    n, start = len(messages), 0
    while start < n and messages[start]["role"] == "system":
        start += 1
    last_user = next((i for i in range(n - 1, start - 1, -1) if messages[i]["role"] == "user"), n)
    cut, tail = n, 0
    while cut > last_user and tail + sizes[cut - 1] <= trigger // 4:
        cut -= 1
        tail += sizes[cut]
    while cut < n and messages[cut]["role"] == "tool":
        cut += 1  # a kept tool result needs its call
    keep_last = 0 if cut <= start else n - cut  # keeping everything leaves nothing to summarise

    # 4. Compact and measure again; once more keeping nothing; then stop instead of thrashing.
    after = before
    for keep in [keep_last, 0] if keep_last else [0]:
        result = compact(messages, keep)
        # Ending on an assistant message when the model was due to speak makes small models stop.
        if n and messages[-1]["role"] in ("user", "tool") and result and result[-1]["role"] == "assistant":
            result = result + [{"role": "user", "content": CONTINUE}]
        after = sum(estimate(m) for m in result) + hidden
        if after <= trigger:
            return {"messages": result, "compacted": True, "tokens_before": before, "tokens_after": after}
    raise AutoCompactError(
        "auto_compact: still %d tokens after compacting, over the limit of %d; not compacting again" % (after, trigger)
    )
