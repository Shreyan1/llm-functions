# Test driver: reads a scenario input on stdin, calls skills, then load_skill for each call, prints the result.
# Input: {"folders", "max_index_chars"?, "max_skill_bytes"?, "calls"?: [arguments, ...], "remove"?: [paths],
#         "messages"?: [...], "write_bytes"?: {path: [bytes]}}.
# A call that is not a string is written out as compact JSON. "remove" deletes files after the index is built.
# With "messages", the index joins the first (system) message and the model's load_skill calls are run.

import copy
import json
import os
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from llm import from_env  # noqa: E402
from skills import load_skill, skills  # noqa: E402

args = json.load(sys.stdin)
for name, values in (args.get("write_bytes") or {}).items():
    pathlib.Path(name).write_bytes(bytes(values))
before = copy.deepcopy(args)
try:
    found = skills(args["folders"], max_index_chars=args.get("max_index_chars", 4000),
                   max_skill_bytes=args.get("max_skill_bytes", 20000))
    for path in args.get("remove", []):
        os.remove(path)
    calls = [c if isinstance(c, str) else json.dumps(c, separators=(",", ":"), ensure_ascii=False)
             for c in args.get("calls", [])]
    if "messages" in args:
        first = args["messages"][0]
        messages = [dict(first, content=first["content"] + "\n\n" + found["text"])] + args["messages"][1:]
        message = from_env()(messages, [found["tool"]] if found["tool"] else None)["message"]
        calls = [c["function"]["arguments"] for c in message.get("tool_calls") or []
                 if c["function"]["name"] == "load_skill"]
    loads = [load_skill(found["skills"], c, max_skill_bytes=args.get("max_skill_bytes", 20000)) for c in calls]
    out = {"result": {"found": found, "loads": loads}}
    if args != before:
        out = {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
