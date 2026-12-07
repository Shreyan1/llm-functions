# Test driver: reads a scenario input on stdin, runs its steps against one working-folder state, prints the results.
#
# Input: {"steps": [...]}. Each step is one call; its result, or {"error"}, is recorded, and the state carries on:
#   {"op": "start", "root", "home"?, "allow_broad"?}
#   {"op": "add", "path", "allow_broad"?, "max_dirs"?}      {"op": "remove", "path"}      {"op": "cd", "path"}
#   {"op": "check", "path"}                                  {"op": "describe"}
# A step may carry its own "state", used instead of the one carried on (to test a broken state).

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent)]

from working_dirs import add_dir, change_dir, check_path, describe_dirs, remove_dir, start_dirs  # noqa: E402


def call(step, state):
    op = step["op"]
    if op == "start":
        return start_dirs(step["root"], home=step.get("home", ""), allow_broad=step.get("allow_broad", False))
    if op == "add":
        return add_dir(state, step["path"], allow_broad=step.get("allow_broad", False),
                       max_dirs=step.get("max_dirs", 8))
    if op == "remove":
        return remove_dir(state, step["path"])
    if op == "cd":
        return change_dir(state, step["path"])
    if op == "check":
        return check_path(state, step["path"])
    return describe_dirs(state)


def run(args):
    state, results = None, []
    for step in args["steps"]:
        use = step.get("state", state)
        before = copy.deepcopy(use)
        try:
            out = call(step, use)
        except Exception as e:
            results.append({"error": str(e)})
            continue
        if use != before:
            raise RuntimeError("driver: the function changed its input")
        results.append(out)
        state = out if step["op"] == "start" else out.get("state", state)
    return results


args = json.load(sys.stdin)
try:
    out = {"result": run(args)}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
