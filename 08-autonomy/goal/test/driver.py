# Test driver: reads a scenario input on stdin, runs goal with the real agent_loop and a scripted check.

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "01-loop" / "agent-loop"),
                str(HERE.parents[2] / "00-start-here" / "client")]

from agent_loop import agent_loop  # noqa: E402
from goal import goal, judge  # noqa: E402
from llm import from_env  # noqa: E402

args = json.load(sys.stdin)
before = copy.deepcopy(args)
files = dict(args.get("fake_files", {}))
checks_done = [0]


def fake_tool(name, arguments):
    # read_file and write_file work on the in-memory files.
    try:
        values = json.loads(arguments)
    except ValueError:
        values = None
    if not isinstance(values, dict) or not isinstance(values.get("path"), str):
        return "error: arguments must be a JSON object with a path"
    path = values["path"]
    if name == "read_file":
        return files[path] if path in files else "error: no such file"
    if name == "write_file" and isinstance(values.get("content"), str):
        files[path] = values["content"]
        return "ok"
    return "error: unknown tool or missing content"


def run_tools(message):
    return [{"role": "tool", "tool_call_id": c["id"], "content": fake_tool(c["function"]["name"],
            c["function"]["arguments"])} for c in message["tool_calls"]]


def check(messages):
    # A judge, a file check, or the next scripted result (the last one repeats).
    if "condition" in args:
        return judge(messages, llm, args["condition"])
    if "file_check" in args:
        path, want = args["file_check"]["path"], args["file_check"]["want"]
        if path not in files:
            return {"met": False, "output": path + " does not exist."}
        got = files[path].strip()
        if got == want:
            return {"met": True, "output": path + " contains the right answer."}
        return {"met": False, "output": path + " contains \"" + got + "\", which is wrong."}
    checks = args["checks"]
    result = checks[min(checks_done[0], len(checks) - 1)]
    checks_done[0] += 1
    if "error" in result:
        raise RuntimeError(result["error"])
    return result


def run_agent(messages, turns_left):
    if args.get("broken_agent"):
        return {"messages": messages}
    return agent_loop(messages, llm, args.get("tools", []), run_tools, max_turns=turns_left)


try:
    llm = from_env()
    out = {"result": goal(args["messages"], run_agent, check,
                          max_rounds=args.get("max_rounds", 5), max_turns=args.get("max_turns", 100))}
    if args != before:
        out = {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
