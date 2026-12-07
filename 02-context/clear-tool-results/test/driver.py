# Test driver: reads a scenario input on stdin, calls clear_tool_results, prints the result.
# With a "question" in the input, it also asks the model that question about the
# cleared conversation (live cases only; scripted cases leave it out).

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from clear_tool_results import clear_tool_results  # noqa: E402
from llm import from_env  # noqa: E402


def size(messages):
    return sum(len(m.get("content") or "") for m in messages)


args = json.load(sys.stdin)
before = copy.deepcopy(args)
try:
    result = clear_tool_results(
        args["messages"],
        keep_recent=args.get("keep_recent", 3),
        min_chars=args.get("min_chars", 200),
        min_batch_chars=args.get("min_batch_chars", 2000),
        exclude_tools=args.get("exclude_tools", []),
    )
    if "question" in args:
        request = result["messages"] + [{"role": "user", "content": args["question"]}]
        result["request_chars_before"] = size(args["messages"]) + len(args["question"])
        result["request_chars"] = size(request)
        result["answer"] = from_env()(request, None)["message"]["content"]
    out = {"result": result} if args == before else {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
