# Test driver: reads a scenario input on stdin, calls suggest_rules, prints the result.
# Input: {"sessions", "rules"?, "root"?, "min_count"?, "min_sessions"?, "max_sessions"?, "max_bytes"?}.
# The existing rules are checked with check_permission from 06-safety/permission-rules.

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[1] / "permission-rules")]

from permission_rules import check_permission  # noqa: E402
from suggest_rules import suggest_rules  # noqa: E402

args = json.load(sys.stdin)
before = copy.deepcopy(args)
try:
    root = args.get("root", "")
    rules = args.get("rules", {})
    out = {"result": suggest_rules(
        args["sessions"],
        lambda name, arguments: check_permission(name, arguments, rules, root=root),
        root=root,
        min_count=args.get("min_count", 3),
        min_sessions=args.get("min_sessions", 2),
        max_sessions=args.get("max_sessions", 50),
        max_bytes=args.get("max_bytes", 2000000),
    )}
    if args != before:
        out = {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
