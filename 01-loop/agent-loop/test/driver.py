# Test driver: reads a scenario input on stdin, runs agent_loop with fake tools, prints the result.

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from agent_loop import agent_loop  # noqa: E402
from llm import from_env  # noqa: E402

args = json.load(sys.stdin)
before = copy.deepcopy(args)
fake_files = args.get("fake_files", {})


def fake_tool(name, arguments):
    # read_file looks the path up in fake_files; add adds two integers.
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
    return "error: unknown tool " + name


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


def clear_old_tool_results(messages):
    # Replace every tool result except the latest ones with a short marker.
    keep_from = len(messages)
    while keep_from > 0 and messages[keep_from - 1]["role"] == "tool":
        keep_from -= 1
    out = []
    for i, m in enumerate(messages):
        if i < keep_from and m["role"] == "tool":
            m = dict(m, content="[cleared]")
        out.append(m)
    return out


try:
    hook = clear_old_tool_results if args.get("before_turn") == "clear_old_tool_results" else None
    out = {"result": agent_loop(
        args["messages"],
        from_env(),
        args.get("tools", []),
        run_tools,
        max_turns=args.get("max_turns", 20),
        before_turn=hook,
    )}
    if args != before:
        out = {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
