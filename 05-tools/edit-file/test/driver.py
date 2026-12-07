# Test driver: reads a scenario input on stdin, calls edit_file, prints the result.
#
# Two kinds of input:
#   {"path", "old", "new", "replace_all"?, "root"?}   call edit_file directly (no model)
#   {"path", "task"}                                   give the model the file and the tool, apply its
#                                                      call; on an error, feed it back once (one retry round)
# "write_bytes" writes raw bytes first, for files that are not valid UTF-8. "mode" (octal text) sets the
# file's permissions first, and the result then reports them after the edit.

import copy
import json
import os
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from edit_file import edit_file, edit_file_tool  # noqa: E402
from llm import from_env  # noqa: E402

SYSTEM = "You are a coding assistant. You change files only by calling the edit_file tool."
BAD_ARGUMENTS = "edit_file: the arguments must be a JSON object with the strings path, old_text and new_text."


def apply_call(call):
    # Run one tool call. Returns (ok, text for the model).
    try:
        args = json.loads(call["function"]["arguments"])
    except ValueError:
        return False, BAD_ARGUMENTS
    if not isinstance(args, dict) or not all(isinstance(args.get(k), str) for k in ("path", "old_text", "new_text")):
        return False, BAD_ARGUMENTS
    try:
        replace_all = args.get("replace_all") is True
        return True, edit_file(args["path"], args["old_text"], args["new_text"], replace_all=replace_all)
    except Exception as e:
        return False, str(e)


def run_live(args, llm):
    with open(args["path"], encoding="utf-8", newline="") as f:
        content = f.read()
    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user",
         "content": "Here is the file " + args["path"] + ":\n\n```\n" + content + "```\n\n" + args["task"]},
    ]
    outcome = "the model did not call edit_file"
    for round_number in (1, 2):  # the first attempt plus at most one retry
        message = llm(messages, [edit_file_tool()])["message"]
        calls = message.get("tool_calls") or []
        if not calls:
            return {"rounds": round_number, "failed": "the model did not call edit_file"}
        ok, outcome = apply_call(calls[0])
        if ok:
            return {"rounds": round_number, "message": outcome}
        # Keep only the call we answered, so every tool call has its result.
        messages = messages + [dict(message, tool_calls=calls[:1]),
                               {"role": "tool", "tool_call_id": calls[0]["id"], "content": outcome}]
    return {"rounds": 2, "failed": outcome}


args = json.load(sys.stdin)
for name, values in (args.get("write_bytes") or {}).items():
    pathlib.Path(name).write_bytes(bytes(values))
before = copy.deepcopy(args)
try:
    root = args.get("root", ".")
    if "mode" in args:
        os.chmod(os.path.join(root, args["path"]), int(args["mode"], 8))
    if "task" in args:
        result = run_live(args, from_env())
    else:
        result = {"message": edit_file(args["path"], args["old"], args["new"],
                                       replace_all=args.get("replace_all", False), root=root)}
    # Read the file back without newline translation, so "\r\n" shows in the result.
    with open(os.path.join(root, args["path"]), encoding="utf-8", newline="") as f:
        result["file"] = f.read()
    if "mode" in args:
        result["mode"] = format(os.stat(os.path.join(root, args["path"])).st_mode & 0o777, "o")
    out = {"result": result} if args == before else {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
