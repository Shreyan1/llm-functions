# Test driver: reads a scenario input on stdin, calls advisor, prints the result.
#
# Two kinds of input:
#   {"tool": true}                                            the tool definition for the working model
#   {"arguments", "messages", "calls_used", "max_calls"?, ...}  one advisor call

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from advisor import advisor, advisor_tool  # noqa: E402
from llm import from_env  # noqa: E402

args = json.load(sys.stdin)
before = copy.deepcopy(args)
try:
    if "tool" in args:
        result = advisor_tool()
    else:
        result = advisor(
            args["arguments"],
            args.get("messages", []),
            from_env(),
            args.get("calls_used", 0),
            max_calls=args.get("max_calls", 3),
            max_context_chars=args.get("max_context_chars", 8000),
            max_answer_chars=args.get("max_answer_chars", 1500),
        )
    out = {"result": result} if args == before else {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
