# Test driver: makes each call in "calls" with one client and prints the replies.

import copy
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from llm import from_env  # noqa: E402

args = json.load(sys.stdin)
before = copy.deepcopy(args)
try:
    llm = from_env()
    out = {"result": {"replies": [llm(call["messages"], call.get("tools")) for call in args["calls"]]}}
except Exception as e:
    out = {"error": str(e)}
if args != before:
    out = {"error": "driver: the function changed its input"}
json.dump(out, sys.stdout, ensure_ascii=False)
