# Test driver: applies a list of operations under $WORKDIR, prints each one's return value.
#
# Ops: begin, before_write, write and delete (the agent's edit tool: before_write,
# then change the file), shell_write, shell_remove and shell_link (changes the checkpoints
# never see: a file written, a folder removed, a file or folder replaced by a symbolic link), rewind, list.
# A failing op records {"error": ...} and the next op runs.

import copy
import json
import os
import pathlib
import shutil
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from checkpoints import begin, before_write, list_checkpoints, rewind  # noqa: E402


def apply(op, root, store, cap):
    kind = op["op"]
    if kind == "begin":
        return begin(store, op["id"], op["message_index"], cap)
    if kind == "before_write":
        return before_write(store, root, op["path"])
    if kind == "list":
        return list_checkpoints(store)
    if kind == "rewind":
        return rewind(store, root, op["id"], op.get("messages"))
    saved = None
    if kind in ("write", "delete"):
        saved = before_write(store, root, op["path"])
    full = os.path.join(root, op["path"])
    if kind == "shell_link":
        if os.path.isdir(full):
            shutil.rmtree(full)
        else:
            os.remove(full)
        os.symlink(op["target"], full)
    elif kind == "shell_remove":
        shutil.rmtree(full)
    elif kind == "delete":
        os.remove(full)
    else:
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(op["content"])
    return saved


args = json.load(sys.stdin)
before = copy.deepcopy(args)
results = []
for op in args["ops"]:
    try:
        results.append(apply(op, args["root"], args["store"], args.get("max_checkpoints", 100)))
    except Exception as e:
        results.append({"error": str(e)})
if args != before:
    sys.exit(print(json.dumps({"error": "driver: the function changed its input"})))
json.dump({"result": results}, sys.stdout, ensure_ascii=False)
