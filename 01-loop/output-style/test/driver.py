# Test driver: reads a scenario input on stdin, calls one of the functions, prints the result.
# Input: {"op": "style", "choice"} | {"op": "list", "folder"} | {"op": "switch", "prompt", "current", "choice"}
#        | {"op": "chat", "core", "turns": [{"choice", "user"}]}, each with an optional "max_bytes".
# "write_bytes": {path: [bytes]} writes files that cannot be given as text, before the call.
# "chat" builds the system prompt from the first turn's style, switches style on later turns,
# and sends the conversation to the model each turn, so the requests show the system prompt sent.

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from llm import from_env  # noqa: E402
from output_style import list_styles, output_style, switch_style  # noqa: E402


def chat(args, max_bytes):
    llm = from_env()
    style = output_style(args["turns"][0]["choice"], max_bytes)
    prompt, section = args["core"] + "\n\n" + style["section"], style["section"]
    messages, replies, changed = [{"role": "system", "content": prompt}], [], []
    for turn in args["turns"]:
        if len(messages) > 1:
            new = switch_style(prompt, section, turn["choice"], max_bytes)
            prompt, section = new["prompt"], new["section"]
            changed.append(new["changed"])
            messages[0] = {"role": "system", "content": prompt}
        messages.append({"role": "user", "content": turn["user"]})
        reply = llm(messages, None)["message"]["content"]
        messages.append({"role": "assistant", "content": reply})
        replies.append(reply)
    return {"replies": replies, "changed": changed}


args = json.load(sys.stdin)
for name, values in (args.get("write_bytes") or {}).items():
    pathlib.Path(name).write_bytes(bytes(values))
before = copy.deepcopy(args)
try:
    max_bytes = args.get("max_bytes", 4000)
    if args["op"] == "style":
        result = output_style(args["choice"], max_bytes)
    elif args["op"] == "list":
        result = list_styles(args["folder"], max_bytes)
    elif args["op"] == "switch":
        result = switch_style(args["prompt"], args["current"], args["choice"], max_bytes)
    else:
        result = chat(args, max_bytes)
    out = {"result": result}
    if args != before:
        out = {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
