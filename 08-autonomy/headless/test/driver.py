# Test driver: reads a scenario input on stdin, runs headless around the real agent_loop with fake tools,
# a fake clock and a permission table, and prints the report and the events.

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "01-loop" / "agent-loop"),
                str(HERE.parents[2] / "00-start-here" / "client")]

from agent_loop import agent_loop  # noqa: E402
from headless import headless  # noqa: E402
from llm import from_env  # noqa: E402

args = json.load(sys.stdin)
before = copy.deepcopy(args)
files = dict(args.get("fake_files", {}))
ticks = [0]
events = []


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
    results = []
    for call in message["tool_calls"]:
        name = call["function"]["name"]
        if name == args.get("crash_on"):
            raise RuntimeError("fake runner crashed on " + name)
        results.append({"role": "tool", "tool_call_id": call["id"],
                        "content": fake_tool(name, call["function"]["arguments"])})
    return results


def clock():
    # Each reading is `tick` seconds after the one before, starting at 0.
    now = ticks[0] * args.get("tick", 1)
    ticks[0] += 1
    return now


def run_agent(messages, llm, run):
    if args.get("broken_agent"):
        return {"messages": messages}
    return agent_loop(messages, llm, args.get("tools", []), run, max_turns=args.get("agent_max_turns", 100))


def permission(name, arguments):
    return args.get("permissions", {}).get(name, "ask")


try:
    report = headless(args["messages"], run_agent, from_env(), run_tools, permission, clock,
                      max_turns=args.get("max_turns", 50), max_seconds=args.get("max_seconds", 600),
                      max_refusals=args.get("max_refusals", 3),
                      on_event=events.append if args.get("events") else None)
    out = {"result": {"report": report, "events": events}}
    if args != before:
        out = {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
