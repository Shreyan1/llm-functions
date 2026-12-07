# Test driver: reads a scenario input on stdin, runs each check, prints the outcomes.
# Input: {"mode", "rules"?, "kinds"?, "hard_deny"?, "root"?, "checks": [{"tool", "arguments", "verdict"?, "mode"?}]}.
# A check without a "verdict" gets one from check_permission (06-safety/permission-rules) with input "rules".
# `arguments` is the JSON string a model would send; an object is written out as compact JSON.

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[1] / "permission-rules")]

from approval_modes import apply_mode  # noqa: E402
from permission_rules import check_permission  # noqa: E402

args = json.load(sys.stdin)
before = copy.deepcopy(args)
try:
    outcomes = []
    root = args.get("root", "")
    for check in args["checks"]:
        arguments = check["arguments"]
        if not isinstance(arguments, str):
            arguments = json.dumps(arguments, separators=(",", ":"), ensure_ascii=False)
        verdict = check.get("verdict")
        if verdict is None:
            verdict = check_permission(check["tool"], arguments, args.get("rules", {}), root=root)
        outcomes.append(apply_mode(check.get("mode", args.get("mode")), check["tool"], arguments, verdict,
                                   kinds=args.get("kinds"), hard_deny=args.get("hard_deny"), root=root))
    out = {"result": outcomes}
except Exception as e:
    out = {"error": str(e)}
if args != before:
    out = {"error": "driver: the function changed its input"}
json.dump(out, sys.stdout, ensure_ascii=False)
