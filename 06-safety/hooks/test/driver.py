# Test driver: reads a scenario input on stdin, calls run_hooks, prints the verdict.
# Input: {"event", "tool", "arguments", "hooks", "result"?, "result_size"?, "max_bytes"?, "cwd"?}.
# `arguments` is the JSON string a model would send; an object is written out as compact JSON.
# "result_size": n makes the tool's result n letters x, to test input larger than a pipe holds.

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent)]

from hooks import run_hooks  # noqa: E402

args = json.load(sys.stdin)
before = copy.deepcopy(args)
try:
    arguments = args["arguments"]
    if not isinstance(arguments, str):
        arguments = json.dumps(arguments, separators=(",", ":"), ensure_ascii=False)
    result = "x" * args["result_size"] if "result_size" in args else args.get("result")
    out = {"result": run_hooks(args["event"], args["tool"], arguments, args["hooks"], args.get("cwd", "."),
                               result=result, max_bytes=args.get("max_bytes", 10000))}
except Exception as e:
    out = {"error": str(e)}
if args != before:
    out = {"error": "driver: the function changed its input"}
json.dump(out, sys.stdout, ensure_ascii=False)
