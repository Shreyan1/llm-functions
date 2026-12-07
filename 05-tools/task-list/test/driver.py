# Test driver: reads a scenario input on stdin, calls task_list, prints the result.
#
# Three kinds of input:
#   {"tool": true, "max_tasks"?}                       the tool definition
#   {"arguments", "previous"?, "max_tasks"?}           call task_list directly (no model)
#   {"messages", "previous"?}                          give the model the tool, apply its call;
#                                                      on an error, feed it back once (one retry round)

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from llm import from_env  # noqa: E402
from task_list import TaskListError, task_list, task_list_tool  # noqa: E402


def run_model(messages, previous, llm):
    outcome = "the model did not call task_list"
    for round_number in (1, 2):  # the first attempt plus at most one retry
        message = llm(messages, [task_list_tool()])["message"]
        calls = message.get("tool_calls") or []
        if not calls:
            return {"rounds": round_number, "failed": "the model did not call task_list"}
        try:
            return dict(task_list(calls[0]["function"]["arguments"], previous=previous), rounds=round_number)
        except TaskListError as e:
            outcome = str(e)
        # Keep only the call we answered, so every tool call has its result.
        messages = messages + [dict(message, tool_calls=calls[:1]),
                               {"role": "tool", "tool_call_id": calls[0]["id"], "content": outcome}]
    return {"rounds": 2, "failed": outcome}


args = json.load(sys.stdin)
before = copy.deepcopy(args)
try:
    max_tasks = args.get("max_tasks", 20)
    if "tool" in args:
        result = task_list_tool(max_tasks)
    elif "messages" in args:
        result = run_model(args["messages"], args.get("previous", []), from_env())
    else:
        result = task_list(args["arguments"], previous=args.get("previous", []), max_tasks=max_tasks)
    out = {"result": result} if args == before else {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
