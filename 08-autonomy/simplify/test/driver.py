# Test driver: reads a scenario input on stdin, calls simplify, prints the result.

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from simplify import simplify  # noqa: E402
from llm import from_env  # noqa: E402

args = json.load(sys.stdin)
before = copy.deepcopy(args)
try:
    out = {"result": simplify(
        args["diff"],
        args.get("files", {}),
        from_env(),
        max_edits=args.get("max_edits", 5),
        max_chars=args.get("max_chars", 24000),
        max_reply_chars=args.get("max_reply_chars", 16000),
    )}
    if args != before:
        out = {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
