# deferred_tools - send a one-line index of many tools, and full definitions only of those the model loads.
#
#   state = deferred_tools(tools, keep=["read_file"])                   # first request: kept tools + load_tools
#   state = deferred_tools(tools, state["loaded"], arguments, keep=["read_file"])   # the model called load_tools
#   # send state["tools"] with the next request; state["content"] is the tool result for that call
#
# tools: OpenAI tool definitions. Returns {"tools": [...], "loaded": [names], "content": str}; inputs unchanged.
# Independent reference code. Not the source of any product.

import json

LOAD_TOOLS = "load_tools"
INTRO = (
    "Load the full definitions of more tools so that you can call them. Give exact names from "
    "this list, or a few words to search for. Tools you can load:"
)
HOW = 'load_tools needs a JSON object such as {"names": ["read_file"]} or {"query": "edit a file"}.'
HINT = "Use an exact name from the list in the load_tools description, or other search words."
PUNCTUATION = ".,;:!?\"'`()[]{}"
STOP_WORDS = ("the", "and", "for", "with", "from", "that", "this", "tool", "tools")
LINE_CHARS = 80


class DeferredToolsError(Exception):
    pass


def deferred_tools(tools, loaded=(), arguments=None, keep=(), max_loaded=10, max_results=5):
    if max_loaded < 1:
        raise DeferredToolsError("deferred_tools: max_loaded must be 1 or more")
    if max_results < 1:
        raise DeferredToolsError("deferred_tools: max_results must be 1 or more")
    # 1. Index: every tool by name, and one line for each tool that is not kept.
    keep_set, by_name, lower, kept, index = set(keep), {}, {}, [], []
    for tool in tools:
        name = (tool.get("function") or {}).get("name")
        if not isinstance(name, str) or not name:
            raise DeferredToolsError("deferred_tools: every tool needs a function name")
        if name in by_name or name == LOAD_TOOLS:
            raise DeferredToolsError('deferred_tools: two tools are named "%s"' % name)
        by_name[name], lower[name.lower()] = tool, name
        if name in keep_set:
            kept.append(tool)
        else:
            first = (tool["function"].get("description") or "").strip().split("\n")[0]
            index.append("- " + name + ": " + clip(first, LINE_CHARS))
    for name in keep:
        if name not in by_name:
            raise DeferredToolsError('deferred_tools: "%s" in keep is not in tools' % name)
    loaded = list(dict.fromkeys(loaded))  # drop repeats, keep the order of loading
    for name in loaded:
        if name not in by_name or name in keep_set:
            raise DeferredToolsError('deferred_tools: "%s" in loaded is not a deferred tool' % name)

    # 2. Handle the model's load_tools call, if there is one.
    content = ""
    if arguments is not None:
        loaded, content = load(arguments, by_name, lower, keep_set, loaded, max_loaded, max_results)

    # 3. Next tools list: kept tools, load_tools, then loaded tools in the order they were loaded.
    #    Loaded tools only ever join at the end, so the start of the request stays the same.
    meta = [load_tools_definition(index)] if index else []
    return {"tools": kept + meta + [by_name[n] for n in loaded], "loaded": loaded, "content": content}


def load(arguments, by_name, lower, keep_set, loaded, max_loaded, max_results):
    # 2a. Read the arguments; a small model may send "" for {} or text that is not JSON.
    try:
        args = json.loads(arguments) if arguments.strip() else {}
    except ValueError:
        args = None
    if not isinstance(args, dict):
        return loaded, HOW
    raw = args.get("names", args.get("name"))  # "name" is a common small-model slip
    raw = raw if isinstance(raw, list) else [raw]
    query = clip(args["query"].strip(), 200) if isinstance(args.get("query"), str) else ""
    asked = [w for item in raw if isinstance(item, str) for w in split(item)]  # "a, b" becomes a and b
    if not asked and not query:
        return loaded, HOW

    # 2b. Exact names, ignoring case. Names not found are searched for as words.
    wanted = [lower[w.lower()] for w in asked if w.lower() in lower]
    missing = [w for w in asked if w.lower() not in lower]
    hits = search(query + " " + " ".join(missing), by_name, max_results)

    # 2c. Load what is new, up to max_loaded; already loaded and kept tools stay as they are.
    have, new, already, over = set(loaded), [], [], []
    for name in dict.fromkeys(wanted + hits):
        if name in have or name in keep_set:
            already.append(name)
        elif len(loaded) + len(new) >= max_loaded:
            over.append(name)
        else:
            new.append(name)
    lines = [text for show, text in (
        (new, "Loaded: " + ", ".join(new) + ". You can call them now."),
        (already, "Already loaded: " + ", ".join(already) + "."),
        (over, "Not loaded, because at most %d tools can be loaded: %s." % (max_loaded, ", ".join(over))),
        (missing, clip("Not found by name: " + ", ".join(missing), 200) + "."),
        (query and not hits, 'No tools match "' + query + '".'),
        (not new and not already and not over, HINT),
    ) if show]
    return loaded + new, "\n".join(lines)


def search(text, by_name, max_results):
    # Score every tool, kept ones too. 2 for a word in its name, 1 for a word in its description or arguments.
    words = [w for w in split(text.lower()) if len(w) >= 3 and w not in STOP_WORDS]
    scored = []
    for position, (name, tool) in enumerate(by_name.items()):
        f = tool["function"]
        params = list(((f.get("parameters") or {}).get("properties") or {}).keys())
        about = " ".join([f.get("description") or ""] + params).lower()
        low = name.lower()
        score = sum(2 if w in low else 1 if w in about else 0 for w in words)
        if score:
            scored.append((-score, position, name))  # best score first, then the order of tools
    return [name for _, _, name in sorted(scored)[:max_results]]


def load_tools_definition(index):
    # A fresh definition each call, so a caller can change its own copy safely.
    return {"type": "function", "function": {
        "name": LOAD_TOOLS,
        "description": INTRO + "\n" + "\n".join(index),
        "parameters": {"type": "object", "properties": {
            "names": {"type": "array", "items": {"type": "string"}, "description": "Exact tool names from the list."},
            "query": {"type": "string", "description": "Words to search for in tool names and descriptions."},
        }},
    }}


def split(text):
    # Words split at commas and spaces, with punctuation trimmed from each end ("read_file()" -> "read_file").
    return [w.strip(PUNCTUATION) for w in text.replace(",", " ").split() if w.strip(PUNCTUATION)]


def clip(text, limit):
    return text if len(text) <= limit else text[:limit] + "..."
