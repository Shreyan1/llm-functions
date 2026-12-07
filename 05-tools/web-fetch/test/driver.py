# Test driver: reads a scenario input on stdin, calls web_fetch, prints the result.
#
# Four kinds of input. "pages" is a scripted web, {url: {"status", "headers", "body" or "bytes", "error"}},
# so no case ever touches the network. Every result lists the requests the getter received.
#   {"tool": true, "max_chars"?}                       the tool definition
#   {"url", "start"?, options...}                      call web_fetch once
#   {"urls", options...}                               call web_fetch for each URL in turn
#   {"task"}                                           give the model the tool and run its calls, at most 6 rounds
#   {"addresses"}                                      sort IP addresses into public and refused
# options: max_bytes, max_chars, max_redirects, timeout, allow_private.

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from llm import from_env  # noqa: E402
from web_fetch import WebFetchError, is_public_address, web_fetch, web_fetch_tool  # noqa: E402

SYSTEM = "You are a helpful assistant. To read a web page, call the web_fetch tool."
BAD_ARGUMENTS = "web_fetch: the arguments must be a JSON object with a url string and an optional start number."
OPTIONS = ("max_bytes", "max_chars", "max_redirects", "timeout", "allow_private")


def scripted_get(pages, requests):
    def get(url, timeout, max_bytes):
        requests.append({"url": url, "timeout": timeout, "max_bytes": max_bytes})
        page = pages.get(url)
        if page is None:
            raise OSError("the test has no page at this address")
        if "error" in page:
            raise OSError(page["error"])
        body = bytes(page["bytes"]) if "bytes" in page else page.get("body", "").encode("utf-8")
        return {"status": page.get("status", 200), "headers": page.get("headers", {}), "body": body[:max_bytes]}
    return get


def fetch(url, start, args, get):
    # One call: {"text"} or {"failed"} with the error text, which is written for the model.
    try:
        options = {k: args[k] for k in OPTIONS if k in args}
        return {"text": web_fetch(url, start=start, get=get, **options)}
    except WebFetchError as e:
        return {"failed": str(e)}


def run_model(task, args, get, llm):
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": task}]
    for round_number in range(1, 7):
        message = llm(messages, [web_fetch_tool(args.get("max_chars", 10000))])["message"]
        calls = message.get("tool_calls") or []
        if not calls:
            return {"rounds": round_number, "answer": message["content"]}
        try:
            call = json.loads(calls[0]["function"]["arguments"])
        except ValueError:
            call = None
        ok = isinstance(call, dict) and isinstance(call.get("url"), str)
        start = call.get("start", 0) if ok else 0
        if ok and isinstance(start, int) and not isinstance(start, bool):
            outcome = fetch(call["url"], start, args, get)
            text = outcome.get("text", outcome.get("failed"))
        else:
            text = BAD_ARGUMENTS
        # Keep only the call we answered, so every tool call has its result.
        messages = messages + [dict(message, tool_calls=calls[:1]),
                               {"role": "tool", "tool_call_id": calls[0]["id"], "content": text}]
    return {"rounds": 6, "failed": "no answer after 6 rounds"}


args = json.load(sys.stdin)
before = copy.deepcopy(args)
try:
    requests = []
    get = scripted_get(args.get("pages", {}), requests)
    if "tool" in args:
        result = web_fetch_tool(args.get("max_chars", 10000))
    elif "addresses" in args:
        result = {"public": [a for a in args["addresses"] if is_public_address(a)],
                  "refused": [a for a in args["addresses"] if not is_public_address(a)]}
    elif "task" in args:
        result = dict(run_model(args["task"], args, get, from_env()), requests=requests)
    elif "urls" in args:
        outcomes = [fetch(url, 0, args, get) for url in args["urls"]]
        result = {"outcomes": [o.get("text", o.get("failed")) for o in outcomes], "requests": requests}
    else:
        result = dict(fetch(args["url"], args.get("start", 0), args, get), requests=requests)
    out = {"result": result} if args == before else {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
