# Test driver: reads a scenario input on stdin, calls prefix_report (and normalise_request), prints the result.
# With "normalise": true, both requests are normalised first and the normalised current request is
# also printed as compact JSON text, so the key order can be checked.

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent)]

from cache_friendly_prefix import normalise_request, prefix_report  # noqa: E402

args = json.load(sys.stdin)
before = copy.deepcopy(args)
try:
    previous, current = args["previous"], args["current"]
    result = {}
    if args.get("normalise"):
        previous, current = normalise_request(previous), normalise_request(current)
        result["current_json"] = json.dumps(current, separators=(",", ":"), ensure_ascii=False)
    result["report"] = prefix_report(previous, current)
    out = {"result": result} if args == before else {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
