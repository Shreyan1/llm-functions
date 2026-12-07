# Test driver: reads a scenario input on stdin, calls instruction_files, prints the result.
# Input: {"cwd", "root", "names"?, "user_files"?, "allow"?, "max_bytes"?, "max_depth"?}. No model is used.
# "write_bytes" writes raw bytes first, for files that are not valid UTF-8.

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent)]

from instruction_files import instruction_files  # noqa: E402

args = json.load(sys.stdin)
for name, values in (args.get("write_bytes") or {}).items():
    pathlib.Path(name).write_bytes(bytes(values))
before = copy.deepcopy(args)
try:
    out = {"result": instruction_files(
        args["cwd"],
        args["root"],
        names=args.get("names", ["AGENTS.md"]),
        user_files=args.get("user_files", []),
        allow=args.get("allow", []),
        max_bytes=args.get("max_bytes", 16384),
        max_depth=args.get("max_depth", 4),
    )}
except Exception as e:
    out = {"error": str(e)}
if args != before:
    out = {"error": "driver: the function changed its input"}
json.dump(out, sys.stdout, ensure_ascii=False)
