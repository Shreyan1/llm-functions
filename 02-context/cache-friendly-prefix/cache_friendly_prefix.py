# cache_friendly_prefix: say how much of the last request a server can reuse, and what broke it. No model call.
#     report = prefix_report(previous, current)       # {"cause": "tools_reordered", "at": "tools[0]", ...}
#     current = normalise_request(current)            # tools sorted by name, JSON keys sorted
# A request is {"messages": [...], "tools": [...]} in OpenAI chat format. Both functions return new values.
# Independent reference code. Not the source of any product.

import json

CONTEXT = 20  # code points shown before the first difference
WIDTH = 60  # code points shown in each excerpt
NO_BREAK = "No break. Everything the two requests have in common is unchanged."
KEY_ORDER = "Same content as before, but the JSON keys are in a different order."
REORDERED = "The same tools were sent in a different order."
DIGIT_HINT = " The change starts in a number, often a date or a time."


class CacheFriendlyPrefixError(Exception):
    pass


def prefix_report(previous, current):
    old_tools, old_messages = parts(previous, "previous")
    new_tools, new_messages = parts(current, "current")
    # 1. Serialise each tool and each message once: compact JSON, keys in the order given.
    a_tools, b_tools = [dump(t) for t in old_tools], [dump(t) for t in new_tools]
    a_msgs, b_msgs = [dump(m) for m in old_messages], [dump(m) for m in new_messages]
    total = sum(len(s.encode("utf-8")) for s in b_tools + b_msgs)
    # 2. Tools first: hosted APIs build the cached prefix as tools, then system, then messages.
    t = same_start(a_tools, b_tools)
    if t < max(len(a_tools), len(b_tools)):
        cause, detail = tool_cause(old_tools, new_tools, t)
        a, b = a_tools[t] if t < len(a_tools) else "", b_tools[t] if t < len(b_tools) else ""
        return report(b_tools[:t], a, b, cause, "tools[%d]" % t, detail, total)
    # 3. Then messages. Adding messages at the end (or dropping them from the end) breaks nothing.
    m = same_start(a_msgs, b_msgs)
    if m == min(len(a_msgs), len(b_msgs)):
        return report(b_tools + b_msgs[:m], "", "", "none", "", NO_BREAK, total)
    # 4. Name the cause of the first changed message.
    if dump(old_messages[m], True) == dump(new_messages[m], True):
        cause, detail = "key_order", KEY_ORDER
    elif new_messages[m].get("role") == "system":
        cause, detail = "system_changed", "The system message changed."
    else:
        role = new_messages[m].get("role", "")
        cause, detail = "message_changed", "Message %d (%s) changed since the previous request." % (m, role)
    return report(b_tools + b_msgs[:m], a_msgs[m], b_msgs[m], cause, "messages[%d]" % m, detail, total)


def normalise_request(request):
    # 5. Tools sorted by name (stable), then every object's keys sorted. Message text is left as it is.
    tools, _ = parts(request, "request")
    out = dict(request)
    if tools:
        out["tools"] = sorted(tools, key=tool_name)
    return json.loads(dump(out, True))


def parts(request, label):
    if not isinstance(request, dict):
        raise CacheFriendlyPrefixError("cache_friendly_prefix: %s must be an object" % label)
    tools, messages = request.get("tools"), request.get("messages")
    tools, messages = [] if tools is None else tools, [] if messages is None else messages  # missing or null: none
    if not isinstance(tools, list) or not isinstance(messages, list):
        raise CacheFriendlyPrefixError("cache_friendly_prefix: %s.tools and %s.messages must be lists" % (label, label))
    return tools, messages


def dump(value, sort_keys=False):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, sort_keys=sort_keys)


def tool_name(tool):
    return (tool.get("function") or {}).get("name", "")


def same_start(a, b):
    n = 0
    while n < min(len(a), len(b)) and a[n] == b[n]:
        n += 1
    return n


def tool_cause(old, new, t):
    old_names, new_names = [tool_name(x) for x in old], [tool_name(x) for x in new]
    if t < len(old) and t < len(new):
        if dump(old[t], True) == dump(new[t], True):
            return "key_order", KEY_ORDER
        if old_names[t] == new_names[t]:
            return "tool_changed", 'The definition of tool "%s" changed.' % new_names[t]
    if sorted(old_names) == sorted(new_names):
        return "tools_reordered", REORDERED
    known, kept = set(old_names), set(new_names)
    added = [n for n in new_names if n not in known] or (new_names[t:t + 1] if len(new) > len(old) else [])
    if added:
        return "tool_added", 'Tool "%s" was added.' % added[0]
    removed = [n for n in old_names if n not in kept] or old_names[t:t + 1]
    return "tool_removed", 'Tool "%s" was removed.' % removed[0]


def report(shared, a, b, cause, at, detail, total):
    # The shared prefix is every matching item plus the matching start of the first changed one.
    d = same_start(a, b)
    shared_bytes = sum(len(s.encode("utf-8")) for s in shared) + len(b[:d].encode("utf-8"))
    if cause == "system_changed" and d < min(len(a), len(b)) and a[d] in "0123456789" and b[d] in "0123456789":
        detail += DIGIT_HINT
    start = max(0, d - CONTEXT)
    return {"cause": cause, "at": at, "detail": detail,
            "shared_items": len(shared), "shared_tokens": (shared_bytes + 3) // 4, "current_tokens": (total + 3) // 4,
            "previous_text": a[start:start + WIDTH], "current_text": b[start:start + WIDTH]}
