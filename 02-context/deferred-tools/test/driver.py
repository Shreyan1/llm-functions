# Test driver: reads a scenario input on stdin, makes each call in turn, prints every result.
# Input: {"tools", "keep"?, "loaded"?, "max_loaded"?, "max_results"?, "calls": [arguments, ...]}.
# Each call passes on the "loaded" names of the one before. `arguments` is the JSON string a model
# would send; an object is written out as compact JSON, and null means no call (the first request).

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from deferred_tools import deferred_tools  # noqa: E402

args = json.load(sys.stdin)
before = copy.deepcopy(args)
try:
    loaded, results = args.get("loaded", []), []
    for arguments in args["calls"]:
        if arguments is not None and not isinstance(arguments, str):
            arguments = json.dumps(arguments, separators=(",", ":"), ensure_ascii=False)
        state = deferred_tools(
            args["tools"],
            loaded,
            arguments,
            keep=args.get("keep", []),
            max_loaded=args.get("max_loaded", 10),
            max_results=args.get("max_results", 5),
        )
        loaded = state["loaded"]
        results.append(state)
    out = {"result": results}
except Exception as e:
    out = {"error": str(e)}
if args != before:
    out = {"error": "driver: the function changed its input"}
json.dump(out, sys.stdout, ensure_ascii=False)
