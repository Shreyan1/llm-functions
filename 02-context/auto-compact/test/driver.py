# Test driver: reads a scenario input on stdin, calls auto_compact with the real compact, prints the result.

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[1] / "compact"), str(HERE.parents[2] / "00-start-here" / "client")]

from auto_compact import auto_compact  # noqa: E402
from compact import compact  # noqa: E402
from llm import from_env  # noqa: E402

args = json.load(sys.stdin)
before = copy.deepcopy(args)
try:
    llm = from_env()
    out = {"result": auto_compact(
        args["messages"],
        lambda messages, keep_last: compact(messages, llm, keep_last=keep_last),
        args["context_window"],
        reserve_output=args.get("reserve_output", 2048),
        trigger_tokens=args.get("trigger_tokens"),
        usage=args.get("usage"),
        usage_messages=args.get("usage_messages", 0),
    )}
    if args != before:
        out = {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
