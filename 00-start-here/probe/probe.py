# probe: a quick health check for a new model and server.
#   from probe import probe
#   result = probe(llm)
#   print(result["summary"])
# `llm(messages, tools)` is any model function (see 00-start-here/client). Makes five small requests and returns
# {"checks": [{"name", "ok", "detail"}, ...], "ok": bool, "summary": str}. It never raises: a failed request
# becomes a failed check. Run it from a shell with `python3 probe.py` (see the bottom of the file).
# Independent reference code. Not the source of any product.

import json

TOOL = "get_stock_count"
TOOLS = ({"type": "function", "function": {
    "name": TOOL,
    "description": "Return how many units of an item are in the warehouse.",
    "parameters": {"type": "object", "required": ["item"],
                   "properties": {"item": {"type": "string", "description": "The item name, for example widget"}}},
}},)
PLAIN_QUESTION = "What is the capital of France? Answer in one word."
TOOL_REQUEST = "How many widgets are in stock? Use the get_stock_count tool with item set to widget."
TOOL_RESULT = "Units in stock: 7243"
NO_TOOL_QUESTION = "What is the capital of Italy? Answer in one word."
LONG_QUESTION = "Question: what is the vault code? Answer with the number only."
FILLER_BYTES = 24000  # about 6,000 estimated tokens
WORDS = (  # subjects, verbs, objects, places: eight each, for filler that varies
    ("The harbour master", "A travelling surveyor", "The night baker", "Our new librarian",
     "The old ferryman", "A curious botanist", "The village clockmaker", "A retired pilot"),
    ("counted", "painted", "repaired", "measured", "carried", "sketched", "polished", "weighed"),
    ("twelve copper lanterns", "a stack of faded maps", "three crates of green apples", "the broken weather vane",
     "a ledger of tide tables", "seven wooden stools", "a bundle of dry reeds", "the long iron gate"),
    ("beside the quiet canal", "before the morning market", "under the stone bridge", "behind the grain store",
     "along the northern road", "inside the empty chapel", "across the salt marsh", "near the lighthouse stairs"),
)
# Said when an empty reply stopped at the output limit (a thinking model that used all of it on thinking).
CUT_OFF = "The reply was empty at the output limit, probably used up by thinking: raise the limit or turn thinking off."
SETTING = "llama-server option -c, Ollama OLLAMA_CONTEXT_LENGTH, LM Studio's context length at model load"
# Failed warnings do not change `ok`: an agent can estimate token counts and survives a needless tool call.
WARNINGS = {  # rule: allow R6 because this table is only read
    "reports_usage": "no token counts, so context tracking will rely on estimates",
    "answers_without_tools_when_not_needed": "the model may call tools when none is needed",
}


def probe(llm):
    checks = []
    # 1. replies: a plain question gets a non-empty text answer.
    reply1 = run(llm, checks, "replies", [user(PLAIN_QUESTION)], None, lambda r: (
        (True, "The model answered a plain question (%d characters)." % len(text_of(r))) if text_of(r) else
        empty(r, "The reply was empty, so check the model name and the server's chat template.")))

    # 2. reports_usage: the reply carried token counts. Reads reply 1, so it makes no request.
    if reply1 is None:
        add(checks, "reports_usage", False, "skipped: the first request failed, so there is no reply to inspect.")
    elif {"prompt_tokens", "completion_tokens"} <= (reply1.get("usage") or {}).keys():
        add(checks, "reports_usage", True, "The reply included token counts (%d prompt, %d completion)."
            % (reply1["usage"]["prompt_tokens"], reply1["usage"]["completion_tokens"]))
    else:
        add(checks, "reports_usage", False,
            "The reply had no token counts, so context tracking will rely on estimates.")

    # 3. calls_a_tool: given one tool and a request that needs it, the reply calls that tool.
    reply3 = run(llm, checks, "calls_a_tool", [user(TOOL_REQUEST)], TOOLS, judge_call)
    call = next((c for c in calls_of(reply3) if c["function"]["name"] == TOOL), None) if reply3 else None

    # 4. arguments_are_valid: the call's arguments are a JSON object with item = widget.
    # 5. uses_tool_result: answer with a value the model cannot guess; the final answer must contain it.
    if call is None:
        add(checks, "arguments_are_valid", False, "skipped: calls_a_tool failed, so there are no arguments to check.")
        add(checks, "uses_tool_result", False, "skipped: calls_a_tool failed, so there is no tool call to answer.")
    else:
        add(checks, "arguments_are_valid", *check_arguments(call["function"]["arguments"]))
        # Send back only the call we answer, so no tool call is left without a result.
        asked = {"role": "assistant", "content": reply3["message"].get("content") or "", "tool_calls": [call]}
        result = {"role": "tool", "tool_call_id": call["id"], "content": TOOL_RESULT}
        run(llm, checks, "uses_tool_result", [user(TOOL_REQUEST), asked, result], TOOLS, judge_result,
            " (the chat template may reject tool results)")

    # 6. answers_without_tools_when_not_needed: small models that call tools compulsively make poor agents.
    run(llm, checks, "answers_without_tools_when_not_needed", [user(NO_TOOL_QUESTION)], TOOLS, judge_no_tool)

    # 7. keeps_long_context: a fact at the very start of a long prompt must survive.
    prompt = ("Remember this fact: the vault code is 4821.\n\nHere is some unrelated background text.\n\n"
              + make_filler() + "\n\n" + LONG_QUESTION)
    estimate = (len(prompt.encode("utf-8")) + 3) // 4
    run(llm, checks, "keeps_long_context", [user(prompt)], None, lambda r: judge_context(r, estimate))

    # 8. Summarise: `ok` means none of the five required checks failed.
    return summarise(checks)


def run(llm, checks, name, messages, tools, judge, hint=""):
    try:
        reply = llm(messages, tools)
    except Exception as e:
        add(checks, name, False, "The request failed: " + str(e)[:300] + hint)
        return None
    add(checks, name, *judge(reply))
    return reply


def judge_call(r):
    calls = calls_of(r)
    if any(c["function"]["name"] == TOOL for c in calls):
        return True, "The model called " + TOOL + "."
    if calls:
        return False, "The model called " + calls[0]["function"]["name"] + " instead of " + TOOL + "."
    # Local servers differ: some leave an unparsed call in the text, some have no parser enabled.
    return False, ("The model answered in text instead of calling the tool, so the server may not support "
                   "tool calling or the model may not be trained for it.")


def judge_result(r):
    if calls_of(r):
        return False, "The model called a tool again instead of answering from the result."
    if has_number(text_of(r), "7243"):
        return True, "The final answer used the tool result, so the server accepts tool messages."
    return False, "The final answer did not contain 7243, so the model ignored the tool result."


def judge_no_tool(r):
    if calls_of(r):
        return False, "The model called " + calls_of(r)[0]["function"]["name"] + " for a question that needs no tool."
    if not text_of(r):
        return empty(r, "The reply was empty.")
    return True, "The model answered in text without calling a tool."


def judge_context(r, estimate):
    if has_number(text_of(r), "4821"):
        return True, "The model remembered a fact from the start of a prompt of about %d tokens." % estimate
    counted = (r.get("usage") or {}).get("prompt_tokens")
    if counted is not None and counted * 2 < estimate:
        return False, ("The server counted only %d prompt tokens for a prompt of about %d, so it truncated "
                       "the prompt; raise its context length (%s)." % (counted, estimate, SETTING))
    return False, ("The model lost a fact from the start of a prompt of about %d tokens; the most common "
                   "cause is a server context length set too low (%s)." % (estimate, SETTING))


def summarise(checks):
    failed = [c for c in checks if not c["ok"] and c["name"] not in WARNINGS]
    warned = [c["name"] for c in checks if not c["ok"] and c["name"] in WARNINGS]
    summary = "Usable for an agent: every required check passed."
    if failed:
        summary = "Not usable for an agent yet: %d of the 5 required checks failed (%s). Fix this first: %s" % (
            len(failed), ", ".join(c["name"] for c in failed), failed[0]["detail"])
        if warned:
            summary += " Warnings: " + ", ".join(warned) + "."
    elif warned:
        summary = "Usable for an agent, but: " + "; ".join(WARNINGS[n] for n in warned) + "."
    return {"checks": checks, "ok": not failed, "summary": summary}


def check_arguments(arguments):
    try:
        parsed = json.loads(arguments)
    except ValueError:
        return False, "The arguments were not valid JSON."
    if not isinstance(parsed, dict):
        return False, "The arguments were JSON but not an object."
    if "item" not in parsed:
        return False, "The arguments did not include the required parameter item."
    if not isinstance(parsed["item"], str) or parsed["item"].strip().lower() != "widget":
        return False, "The item argument was not widget as asked."
    return True, "The arguments were a JSON object with item set to widget."


def make_filler():
    # Varied, deterministic ASCII text; the small generator gives the same numbers in every language.
    state, n, text = 1, 0, ""
    while len(text) < FILLER_BYTES:
        n += 1
        words = []
        for choices in WORDS:
            state = (state * 75 + 74) % 65537
            words.append(choices[state % 8])
        text += "Entry %d: %s." % (n, " ".join(words)) + ("\n\n" if n % 8 == 0 else " ")
    return text.strip()


# Digits only: a real model answered "7,243" to a result of 7243.
def has_number(answer, digits): return digits in "".join(ch for ch in answer if "0" <= ch <= "9")
def add(checks, name, ok, detail): checks.append({"name": name, "ok": ok, "detail": detail})
def empty(r, otherwise): return (False, CUT_OFF if r.get("finish_reason") == "length" else otherwise)
def calls_of(reply): return reply["message"].get("tool_calls") or []
def text_of(reply): return (reply["message"].get("content") or "").strip()
def user(content): return {"role": "user", "content": content}


if __name__ == "__main__":
    import os  # only this block touches another project file (the client); `probe` imports nothing
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "client"))
    from llm import from_env  # reads LLM_BASE_URL, LLM_MODEL, LLM_API_KEY

    outcome = probe(from_env())
    for c in outcome["checks"]:
        print(("PASS  " if c["ok"] else "FAIL  ") + c["name"] + ": " + c["detail"])
    print("\n" + outcome["summary"])
    sys.exit(0 if outcome["ok"] else 1)
