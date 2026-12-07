# Test driver: reads a scenario input on stdin, calls sandbox_command or find_sandbox, prints the result.
#
# Two kinds of input:
#   {"command", "policy", "platform", "tool", "shell"?}   build the wrapped argument list (no sandbox needed)
#   {"platform", "search_path"}                           look for the sandbox program in a search path

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent)]

from sandbox import find_sandbox, sandbox_command  # noqa: E402

args = json.load(sys.stdin)
before = copy.deepcopy(args)
try:
    if "search_path" in args:
        result = {"tool": find_sandbox(args["platform"], args["search_path"])}
    else:
        result = sandbox_command(args["command"], args["policy"], args["platform"], args["tool"],
                                 shell=args.get("shell", "/bin/bash"))
    out = {"result": result} if args == before else {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
