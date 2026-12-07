# Test driver: reads a scenario input on stdin, runs workflow with each step as a real subagent, prints the result.
#
# Input: {"steps", "tools", "fake_files", "max_steps"?, "max_carry_chars"?, "max_turns"?, "blank_step"?}
# Each step runs as 07-multi-agent/subagent with fake tools; a subagent that gives no answer fails the step.

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[1] / "subagent"), str(HERE.parents[2] / "00-start-here" / "client")]

from llm import from_env  # noqa: E402
from subagent import SYSTEM, subagent, subagent_tool  # noqa: E402
from workflow import workflow  # noqa: E402

args = json.load(sys.stdin)
before = copy.deepcopy(args)
fake_files = args.get("fake_files", {})


def run_tools(message):
    # read_file looks the path up in fake_files.
    results = []
    for call in message["tool_calls"]:
        try:
            path = json.loads(call["function"]["arguments"]).get("path")
        except (ValueError, AttributeError):
            path = None
        text = fake_files[path] if isinstance(path, str) and path in fake_files else "error: no such file"
        results.append({"role": "tool", "tool_call_id": call["id"], "content": text})
    return results


def run_step(name, task):
    if name == args.get("blank_step"):  # a runner that returns only whitespace
        return "  "
    key = subagent_tool([])["function"]["parameters"]["required"][0]  # the argument the subagent tool asks for
    out = subagent(json.dumps({key: task}, ensure_ascii=False), llm, args.get("tools", []), run_tools,
                   system=SYSTEM, max_turns=args.get("max_turns", 4))
    if out["stop_reason"] not in ("done", "max_turns"):
        raise RuntimeError(out["text"])
    return out["text"]


try:
    llm = from_env()
    result = workflow(args["steps"], run_step,
                      max_steps=args.get("max_steps", 10), max_carry_chars=args.get("max_carry_chars", 4000))
    out = {"result": result} if args == before else {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
