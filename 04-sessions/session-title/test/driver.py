# Test driver: reads a scenario input on stdin, calls session_title or rename_title, prints the result.

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from llm import from_env  # noqa: E402
from session_title import rename_title, session_title  # noqa: E402

args = json.load(sys.stdin)
before = copy.deepcopy(args)
try:
    if args.get("op") == "rename":
        out = {"result": rename_title(args["text"], max_chars=args.get("max_chars", 50))}
    else:
        out = {"result": session_title(
            args["request"],
            from_env(),
            first_reply=args.get("first_reply", ""),
            max_words=args.get("max_words", 6),
            max_chars=args.get("max_chars", 50),
        )}
    if args != before:
        out = {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
