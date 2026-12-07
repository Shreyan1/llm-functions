# Test driver: reads a scenario input on stdin, calls init, prints the result.
# Input: {"root", "names"?, "max_chars"?, "max_entries"?, "max_bytes"?, "focus"?}.
# "write_bytes" writes raw bytes first, for files that are not valid UTF-8.

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from init import init  # noqa: E402
from llm import from_env  # noqa: E402

args = json.load(sys.stdin)
for name, values in (args.get("write_bytes") or {}).items():
    pathlib.Path(name).write_bytes(bytes(values))
before = copy.deepcopy(args)
try:
    out = {"result": init(
        args["root"],
        from_env(),
        names=args.get("names", ["AGENTS.md"]),
        max_chars=args.get("max_chars", 2000),
        max_entries=args.get("max_entries", 50),
        max_bytes=args.get("max_bytes", 16384),
        focus=args.get("focus", ""),
    )}
except Exception as e:
    out = {"error": str(e)}
if args != before:
    out = {"error": "driver: the function changed its input"}
json.dump(out, sys.stdout, ensure_ascii=False)
