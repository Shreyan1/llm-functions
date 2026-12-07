# Test driver: reads a scenario input on stdin, runs the operations, prints the results.
# Ops: branch, and append_message, append_compaction and load from session-resume,
# to prove a branch file loads and grows like any other session file.

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[1] / "session-resume")]

from branch import branch  # noqa: E402
from session_resume import append_compaction, append_message, load_session  # noqa: E402

args = json.load(sys.stdin)
before = copy.deepcopy(args)
results = []
for op in args["operations"]:
    try:
        if op["op"] == "branch":
            results.append(branch(op["source"], op["target"], op["keep"]))
        elif op["op"] == "append_message":
            results.append(append_message(op["path"], op["message"]))
        elif op["op"] == "append_compaction":
            results.append(append_compaction(op["path"], op["messages"]))
        else:
            results.append(load_session(op["path"]))
    except Exception as e:
        results.append({"error": str(e)})
if args != before:
    sys.exit(print(json.dumps({"error": "driver: the function changed its input"})))
json.dump({"result": results}, sys.stdout, ensure_ascii=False)
