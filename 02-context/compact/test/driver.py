# Test driver: reads a scenario input on stdin, calls compact, prints the result.

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from compact import compact  # noqa: E402
from llm import from_env  # noqa: E402

args = json.load(sys.stdin)
before = copy.deepcopy(args)
try:
    out = {"result": {"messages": compact(
        args["messages"],
        from_env(),
        focus=args.get("focus", ""),
        keep_last=args.get("keep_last", 0),
        max_tool_chars=args.get("max_tool_chars", 2000),
    )}}
    if args != before:
        out = {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
