# model_switch - one llm over several models: switch between turns, fall back when one fails.
#
#   session = {"active": "big"}
#   llm = model_switch([("big", big_llm), ("small", small_llm)], session)
#   out = agent_loop(messages, llm, tools, run_tools)     # each reply["model"] names who answered
#   print(model_command("/model small", models, session))  # the next turn goes to small
#
# models: (name, llm) pairs, in fallback order. session: a dict the caller keeps and the wrapper updates.
# Independent reference code. Not the source of any product.

REASONING_KEYS = ("reasoning_content", "reasoning", "thinking", "reasoning_details")
NO_TOOLS = ("does not support tools", "tools param requires")  # Ollama; llama.cpp started without --jinja
MAX_LOG = 20  # fallback records kept in session["log"], newest last
MAX_ERROR = 200  # code points of an error kept in a record


class ModelSwitchError(Exception):
    pass


def model_switch(models, session):
    names = [name for name, _ in models]
    if not names:
        raise ModelSwitchError("model_switch: no models given")
    if len(set(names)) != len(names):
        raise ModelSwitchError("model_switch: model names must be unique")
    check_active(session, names)
    for key, empty in (("answered", ""), ("owners", []), ("length", 0), ("log", []), ("calls", 0)):
        session.setdefault(key, empty)

    def llm(messages, tools=None):
        # 1. Order: the active model first, then the others in the order given.
        active = check_active(session, names)
        order = [m for m in models if m[0] == active] + [m for m in models if m[0] != active]
        session["calls"] += 1
        failed = []

        # 2. The conversation got shorter (compacted, rewound): credit what is left to the last model.
        owners = session["owners"]
        if len(messages) < session["length"]:
            owners = session["owners"] = [[0, session["answered"]]] if session["answered"] else []

        for name, model in order:
            # 3. Leave out the reasoning other models wrote; the model's own is sent back unchanged.
            request = for_model(messages, owners, name)
            try:
                reply = model(request, tools)
            except Exception as e:
                # 4. Fall back only on failures another model could avoid; the rest propagate unchanged.
                kind = classify(str(e))
                if kind is None:
                    raise
                error = str(e)[:MAX_ERROR]
                failed.append(name + ": " + error)
                record = {"call": session["calls"], "model": name, "kind": kind, "error": error}
                session["log"] = (session["log"] + [record])[-MAX_LOG:]
                continue

            # 5. Remember which model wrote the message that goes at this position, and report it.
            if not owners or owners[-1][1] != name:
                session["owners"] = owners + [[len(messages), name]]
            session["answered"], session["length"] = name, len(messages)
            return dict(reply, model=name)

        # 6. Every model failed in a way worth retrying elsewhere.
        raise ModelSwitchError("model_switch: every model failed: " + "; ".join(failed))

    return llm


def model_command(text, models, session):
    # "/model" lists the models; "/model NAME" makes NAME active from the next call. None: not a /model command.
    words = text.split()
    if not words or words[0] != "/model":
        return None
    names = [name for name, _ in models]
    available = "Available: " + ", ".join(names) + "."
    if len(words) == 1:
        return "Active model: " + session["active"] + ". " + available
    wanted = " ".join(words[1:])
    if wanted not in names:
        return "Unknown model " + wanted + ". " + available
    session["active"] = wanted
    return "Now using " + wanted + ". The conversation carries over."


def check_active(session, names):
    if session.get("active") not in names:
        raise ModelSwitchError("model_switch: the active model must be one of " + ", ".join(names))
    return session["active"]


def classify(error):
    # The kind of failure, read from the client's error text, or None when the request itself is at fault.
    if error.startswith("cannot reach ") or error.startswith("cannot read the response"):
        return "unreachable"  # connection refused, DNS failure, timeout, connection dropped
    if not error.startswith("HTTP "):
        return None  # not an error from the server: a bad reply or a bug, which no other model fixes
    lower = error.lower()
    for phrase in NO_TOOLS:
        if phrase in lower:
            return "no_tools"
    status = error[5:8]
    if status == "404":
        return "not_found"  # this server does not have the model
    if status in ("408", "429") or status.startswith("5"):
        return "overloaded"
    return None  # 400 bad request, 401 bad key, 413 too long, ...: fix the request or the setup


def for_model(messages, owners, name):
    # The messages as model `name` should see them. owners: [start index, model] pairs, in order.
    out, k, owner = [], 0, ""
    for i, m in enumerate(messages):
        while k < len(owners) and owners[k][0] <= i:
            owner = owners[k][1]
            k += 1
        if m["role"] == "assistant" and owner not in ("", name):
            m = without_reasoning(m)
        out.append(m)
    return out


def without_reasoning(message):
    # A copy without reasoning fields or <think> text, which only the model that wrote them understands.
    clean = {key: value for key, value in message.items() if key not in REASONING_KEYS}
    clean["content"] = strip_think(message.get("content") or "")
    return clean


def strip_think(content):
    # Remove every <think>...</think>, and text before a lone </think>. 7 and 8 are the tag lengths.
    found = False
    # rule: allow R2 because each turn removes a tag, so the text shrinks
    while (end := content.find("</think>")) >= 0:
        start = content.find("<think>")
        content = content[:start] + content[end + 8:] if 0 <= start < end else content[end + 8:]
        found = True
    return content.strip() if found else content
