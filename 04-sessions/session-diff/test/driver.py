# Test driver: writes any raw "bytes" files under $WORKDIR, calls session_diff, prints the result.
#
# "bytes": {"name": [0, 255, ...]} creates files that are not UTF-8, which scenario "files" cannot hold.

import copy
import json
import os
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from session_diff import session_diff  # noqa: E402

args = json.load(sys.stdin)
before = copy.deepcopy(args)
try:
    for name, data in (args.get("bytes") or {}).items():
        os.makedirs(os.path.dirname(name) or ".", exist_ok=True)
        pathlib.Path(name).write_bytes(bytes(data))
    out = {"result": session_diff(
        args["root"],
        args["saved"],
        max_bytes=args.get("max_bytes", 1_000_000),
        max_changes=args.get("max_changes", 1_000),
    )}
    if args != before:
        out = {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
