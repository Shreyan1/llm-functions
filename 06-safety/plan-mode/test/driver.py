# Test driver: reads a scenario input on stdin, handles each event in turn, prints every result.
# Input: {"state", "tools", "read_only", "max_plan_chars"?, "events": [event, ...]}. Each event passes on the
# state of the one before. An event is null (no event), {"call": tool call} or {"approve": bool, "feedback"?}.
# A call's arguments may be written as an object; it is sent as compact JSON, as a model would send it.

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from plan_mode import plan_mode  # noqa: E402

args = json.load(sys.stdin)
before = copy.deepcopy(args)
try:
    state, results = args["state"], []
    for event in args["events"]:
        event = event or {}
        call = event.get("call")
        if call is not None and not isinstance((call.get("function") or {}).get("arguments", ""), str):
            text = json.dumps(call["function"]["arguments"], separators=(",", ":"), ensure_ascii=False)
            call = {**call, "function": {**call["function"], "arguments": text}}
        r = plan_mode(
            state,
            args["tools"],
            args["read_only"],
            call=call,
            approve=event.get("approve"),
            feedback=event.get("feedback", ""),
            max_plan_chars=args.get("max_plan_chars", 8000),
        )
        state = r["state"]
        results.append(r)
    out = {"result": results}
except Exception as e:
    out = {"error": str(e)}
if args != before:
    out = {"error": "driver: the function changed its input"}
json.dump(out, sys.stdout, ensure_ascii=False)
