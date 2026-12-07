# Test driver: reads a scenario input on stdin, runs subagent with fake tools, prints the result.
#
# Two kinds of input:
#   {"tool": true, "tools"}                                   the tool definition for the main model
#   {"arguments", "tools", "fake_files", "max_turns"?, ...}   run the subagent on one call's arguments

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from llm import from_env  # noqa: E402
from subagent import SYSTEM, subagent, subagent_tool  # noqa: E402

args = json.load(sys.stdin)
before = copy.deepcopy(args)
fake_files = args.get("fake_files", {})


def fake_tool(name, arguments):
    # read_file looks the path up in fake_files; add adds two integers; anything else is unknown.
    try:
        values = json.loads(arguments)
    except ValueError:
        values = None
    if not isinstance(values, dict):
        return "error: arguments are not a JSON object"
    if name == "read_file":
        path = values.get("path")
        if isinstance(path, str) and path in fake_files:
            return fake_files[path]
        return "error: no such file"
    if name == "add":
        a, b = values.get("a"), values.get("b")
        if type(a) is int and type(b) is int:
            return str(a + b)
        return "error: a and b must be integers"
    return "error: the runner ran unknown tool " + name


def run_tools(message):
    results = []
    for call in message["tool_calls"]:
        name = call["function"]["name"]
        if name == args.get("crash_on"):
            raise RuntimeError("fake runner crashed on " + name)
        results.append({"role": "tool", "tool_call_id": call["id"],
                        "content": fake_tool(name, call["function"]["arguments"])})
    if args.get("drop_last_result"):
        results = results[:-1]
    return results


try:
    if "tool" in args:
        result = subagent_tool(args.get("tools", []))
    else:
        result = subagent(
            args["arguments"],
            from_env(),
            args.get("tools", []),
            run_tools,
            system=args.get("system", SYSTEM),
            max_turns=args.get("max_turns", 10),
            max_answer_chars=args.get("max_answer_chars", 4000),
        )
    out = {"result": result} if args == before else {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
