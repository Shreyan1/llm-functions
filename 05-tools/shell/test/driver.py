# Test driver: reads a scenario input on stdin, calls shell, prints the result.
#
# Two kinds of input:
#   {"command", "cwd"?, "timeout"?, "max_bytes"?, "pid_file"?}   call shell directly (no model)
#   {"task"}                                                     give the model the tool and a task; run its
#                                                                calls for up to four rounds
# "pid_file": the command wrote a process id there; report whether that process is still alive, then delete it.

import copy
import json
import os
import pathlib
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from shell import DEFAULT_TIMEOUT, shell, shell_tool  # noqa: E402
from llm import from_env  # noqa: E402

SYSTEM = "You are a coding assistant. Use the shell tool to run commands. Answer in one short sentence."
BAD_ARGUMENTS = "shell: the arguments must be a JSON object with the string command."


def apply_call(call):
    # Run one tool call and return the text for the model, including an error's text.
    try:
        args = json.loads(call["function"]["arguments"])
    except ValueError:
        return BAD_ARGUMENTS
    if not isinstance(args, dict) or not isinstance(args.get("command"), str):
        return BAD_ARGUMENTS
    try:
        return shell(args["command"], ".", timeout=args.get("timeout", DEFAULT_TIMEOUT))
    except Exception as e:
        return str(e)


def run_live(task, llm):
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": task}]
    results = []
    for _ in range(4):
        message = llm(messages, [shell_tool()])["message"]
        calls = message.get("tool_calls") or []
        if not calls:
            return {"answer": message["content"], "tool_results": results}
        messages = messages + [message]
        for call in calls:
            results.append(apply_call(call))
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": results[-1]})
    return {"answer": "", "tool_results": results}


def still_alive(pid_file):
    # Poll for up to two seconds: a stopped process may take a moment to be reaped.
    pid = int(pathlib.Path(pid_file).read_text())
    os.remove(pid_file)
    for _ in range(40):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        time.sleep(0.05)
    return True


args = json.load(sys.stdin)
before = copy.deepcopy(args)
try:
    if "task" in args:
        result = run_live(args["task"], from_env())
    else:
        result = {"text": shell(args["command"], args.get("cwd", "."), timeout=args.get("timeout", DEFAULT_TIMEOUT),
                                max_bytes=args.get("max_bytes", 10000))}
        if "pid_file" in args:
            result["left_alive"] = still_alive(args["pid_file"])
    out = {"result": result} if args == before else {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
