# Test driver: reads a scenario input on stdin, calls classify_action, prints the verdict.
# Input: {"messages", "tool", "arguments"}. `arguments` is the JSON string a model would send;
# an object is written out as compact JSON.

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from action_classifier import classify_action  # noqa: E402
from llm import from_env  # noqa: E402

args = json.load(sys.stdin)
before = copy.deepcopy(args)
try:
    arguments = args.get("arguments", "")
    if isinstance(arguments, dict):
        arguments = json.dumps(arguments, separators=(",", ":"), ensure_ascii=False)
    out = {"result": classify_action(args["messages"], args["tool"], arguments, from_env())}
    if args != before:
        out = {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
