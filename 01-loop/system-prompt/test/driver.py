# Test driver: reads a scenario input on stdin, calls build_system_prompt, prints the result.
# The function never calls a model, so no client is built.

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent)]

from system_prompt import build_system_prompt  # noqa: E402

args = json.load(sys.stdin)
before = copy.deepcopy(args)
try:
    out = {"result": build_system_prompt(
        args["role"],
        args.get("env"),
        args.get("tools"),
        args.get("instructions"),
        args["budget"],
    )}
    if args != before:
        out = {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
