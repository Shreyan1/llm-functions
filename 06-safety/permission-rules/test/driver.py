# Test driver: reads a scenario input on stdin, runs each check, prints the verdicts.
# Input: {"rules": {...}, "default"?, "fields"?, "root"?, "checks": [{"tool", "arguments"}]}.
# `arguments` is the JSON string a model would send; an object is written out as compact JSON.

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from permission_rules import check_permission  # noqa: E402

args = json.load(sys.stdin)
before = copy.deepcopy(args)
try:
    verdicts = []
    for check in args["checks"]:
        arguments = check["arguments"]
        if not isinstance(arguments, str):
            arguments = json.dumps(arguments, separators=(",", ":"), ensure_ascii=False)
        verdicts.append(check_permission(
            check["tool"],
            arguments,
            args["rules"],
            default=args.get("default", "ask"),
            fields=args.get("fields"),
            root=args.get("root", ""),
        ))
    out = {"result": verdicts}
except Exception as e:
    out = {"error": str(e)}
if args != before:
    out = {"error": "driver: the function changed its input"}
json.dump(out, sys.stdout, ensure_ascii=False)
