# Test driver: reads a scenario input on stdin, calls recap, prints the result.

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from llm import from_env  # noqa: E402
from recap import EDIT_TOOLS, SHELL_TOOLS, recap  # noqa: E402

args = json.load(sys.stdin)
before = copy.deepcopy(args)
try:
    out = {"result": recap(
        args["messages"],
        from_env(),
        max_words=args.get("max_words", 30),
        max_input_chars=args.get("max_input_chars", 12000),
        edit_tools=tuple(args.get("edit_tools", EDIT_TOOLS)),
        shell_tools=tuple(args.get("shell_tools", SHELL_TOOLS)),
    )}
    if args != before:
        out = {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
