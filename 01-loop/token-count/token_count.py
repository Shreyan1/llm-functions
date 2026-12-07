# token_count: estimate how full the context window is, without a tokenizer.
#   used = count_tokens(messages, tools)                       # integer estimate
#   report = context_report(messages, tools, 16000)            # breakdown by kind
#   ratio = calibrate(used, reply["usage"]["prompt_tokens"])   # per-mille, clamped to 500..2000
#   used = count_tokens(messages, tools, calibration=ratio)    # corrected estimate
# Text costs ceil(utf8_bytes / 4); each message adds 4. Nothing here calls a model.
# usage_messages: how many messages the request that produced `usage` held (0 = not given).
# Independent reference code. Not the source of any product.

import json


class TokenCountError(Exception):
    pass


def count_tokens(messages, tools=None, calibration=None):
    check_calibration(calibration)
    # 1. Tool definitions, then 2. every message, each part scaled on its own
    total = scale(tools_tokens(tools), calibration)
    for message in messages:
        own, calls = message_tokens(message)
        total += scale(own + calls, calibration)
    return total


def context_report(messages, tools, context_window, usage=None, calibration=None, usage_messages=0):
    if type(context_window) is not int or context_window <= 0:
        raise TokenCountError("token_count: context_window must be a positive integer")
    check_calibration(calibration)

    # 1. Raw estimate of every part, counted once
    tools_raw = tools_tokens(tools)
    raw = [message_tokens(message) for message in messages]

    # 2. A server-reported prompt size beats any estimate and any calibration argument.
    #    It covers the first n messages; a larger count is stale and ignored.
    n = usage_messages or len(messages)
    reported = (usage or {}).get("prompt_tokens")
    if type(reported) is int and reported > 0 and n <= len(messages):
        seen = tools_raw + sum(own + calls for own, calls in raw[:n])
        calibration = calibrate(seen, reported) if seen > 0 else None
    else:
        reported = None

    # 3. Add each message to its kind; tool calls move out of the assistant message
    kinds = {"system": 0, "tools": scale(tools_raw, calibration), "user": 0,
             "assistant": 0, "tool_calls": 0, "tool_results": 0}
    kind_of = {"system": "system", "assistant": "assistant", "tool": "tool_results"}
    sizes = []
    for index, (message, (own, calls)) in enumerate(zip(messages, raw, strict=True)):
        size = scale(own + calls, calibration)
        calls_size = scale(calls, calibration)
        role = message.get("role")
        kinds[kind_of.get(role, "user")] += size - calls_size  # any other role counts as user
        kinds["tool_calls"] += calls_size
        sizes.append({"index": index, "role": role or "", "tokens": size})

    # 4. Totals: reported plus the estimate of later messages. Free never goes below 0.
    total = sum(kinds.values())
    if reported is not None:
        total = reported + sum(scale(own + calls, calibration) for own, calls in raw[n:])
    free = max(0, context_window - total)
    percent = total * 100 // context_window

    # 5. Three largest messages, biggest first, ties by lower index
    sizes.sort(key=lambda item: (-item["tokens"], item["index"]))
    source = "reported" if reported is not None else "estimated"
    return {**kinds, "total": total, "free": free, "percent": percent, "largest": sizes[:3], "source": source}


def calibrate(estimated, reported):
    if type(estimated) is not int or type(reported) is not int or estimated <= 0 or reported <= 0:
        raise TokenCountError("token_count: calibrate needs two positive integers")
    # reported / estimated in per-mille, rounded half up, clamped to 0.5x..2x
    return max(500, min(2000, (reported * 1000 + estimated // 2) // estimated))


def check_calibration(calibration):
    if calibration is not None and (type(calibration) is not int or calibration <= 0):
        raise TokenCountError("token_count: calibration must be a positive integer (per-mille)")


def scale(tokens, calibration):
    return tokens if calibration is None else (tokens * calibration + 500) // 1000


def text_tokens(value):
    return (len(value.encode("utf-8")) + 3) // 4 if isinstance(value, str) else 0


def message_tokens(message):
    # (own, calls): the message itself (4 for role and template markers), and its tool calls
    own = 4 + text_tokens(message.get("content")) + text_tokens(message.get("tool_call_id"))
    calls = 0
    for call in message.get("tool_calls") or []:
        function = call.get("function") or {}
        calls += text_tokens(call.get("id")) + text_tokens(function.get("name"))
        calls += text_tokens(function.get("arguments"))
    return own, calls


def tools_tokens(tools):
    # each definition as compact JSON, counted on its own
    return sum(text_tokens(json.dumps(tool, separators=(",", ":"), ensure_ascii=False)) for tool in tools or [])
