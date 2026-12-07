# Test driver: reads a scenario input on stdin and prints the result.
# "fn" picks the call. Only "compare" uses the model (one call); the scripted
# scenarios use the other three and never touch it.

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from token_count import calibrate, context_report, count_tokens  # noqa: E402
from llm import from_env  # noqa: E402

args = json.load(sys.stdin)
before = copy.deepcopy(args)
try:
    fn = args["fn"]
    if fn == "count":
        result = count_tokens(args["messages"], args.get("tools"), args.get("calibration"))
    elif fn == "calibrate":
        result = calibrate(args["estimated"], args["reported"])
    elif fn == "report":
        result = context_report(args["messages"], args.get("tools"), args["context_window"],
                                args.get("usage"), args.get("calibration"), args.get("usage_messages", 0))
    elif fn == "compare":
        reply = from_env()(args["messages"], args.get("tools"))
        estimate = count_tokens(args["messages"], args.get("tools"))
        reported = (reply.get("usage") or {}).get("prompt_tokens") or 0
        result = {"estimate": estimate, "reported": reported,
                  "within_factor": reported > 0 and estimate * 3 >= reported and estimate <= reported * 3}
    else:
        raise ValueError("unknown fn " + str(fn))
    out = {"result": result} if args == before else {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
