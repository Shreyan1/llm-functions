# Test driver: reads a scenario input on stdin, calls read_and_search, prints the result.
#
# Three kinds of input:
#   {"tool": true}                                      the three tool definitions
#   {"name", "arguments", "root"?, "max_lines"?, ...}   run one tool call (no model)
#   {"messages"}                                        give the model the tools and run its calls, for at most
#                                                       four rounds, until it answers in text
# "write_bytes" writes raw bytes first, for files that are not valid UTF-8.

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from read_and_search import ReadAndSearchError, read_and_search, read_and_search_tools  # noqa: E402
from llm import from_env  # noqa: E402

LIMITS = ("max_lines", "max_bytes", "max_results", "max_files")


def run_model(messages, llm):
    calls = []
    for round_number in (1, 2, 3, 4):
        message = llm(messages, read_and_search_tools())["message"]
        if not message.get("tool_calls"):
            return {"rounds": round_number, "calls": calls, "answer": message.get("content") or ""}
        messages = messages + [message]
        for call in message["tool_calls"]:
            calls.append(call["function"]["name"])
            try:
                text = read_and_search(call["function"]["name"], call["function"]["arguments"])
            except ReadAndSearchError as e:
                text = str(e)  # the error text is written for the model
            messages = messages + [{"role": "tool", "tool_call_id": call["id"], "content": text}]
    return {"rounds": 4, "calls": calls, "failed": "the model did not answer within four rounds"}


args = json.load(sys.stdin)
for name, values in (args.get("write_bytes") or {}).items():
    pathlib.Path(name).write_bytes(bytes(values))
before = copy.deepcopy(args)
try:
    if "tool" in args:
        result = read_and_search_tools()
    elif "messages" in args:
        result = run_model(args["messages"], from_env())
    else:
        limits = {key: args[key] for key in LIMITS if key in args}
        result = read_and_search(args["name"], args["arguments"], root=args.get("root", "."), **limits)
    out = {"result": result} if args == before else {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
