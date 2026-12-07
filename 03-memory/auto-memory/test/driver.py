# Test driver: reads a scenario input on stdin, calls auto_memory, prints the result.
#
# Four kinds of input:
#   {"tool": true, "max_notes"?, "max_chars"?}              the tool definition
#   {"prompt": path}                                        the text for the next session's prompt
#   {"path", "arguments", "max_notes"?, "max_chars"?}       call auto_memory directly (no model)
#   {"path", "messages"}                                    give the model the tool, apply its call;
#                                                           on an error, feed it back once (one retry round)

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from auto_memory import AutoMemoryError, auto_memory, auto_memory_tool, memory_prompt  # noqa: E402
from llm import from_env  # noqa: E402


def run_model(messages, path, llm):
    outcome = "the model did not call memory"
    for round_number in (1, 2):  # the first attempt plus at most one retry
        message = llm(messages, [auto_memory_tool()])["message"]
        calls = message.get("tool_calls") or []
        if not calls:
            return {"rounds": round_number, "failed": "the model did not call memory"}
        try:
            return dict(auto_memory(path, calls[0]["function"]["arguments"]), rounds=round_number)
        except AutoMemoryError as e:
            outcome = str(e)
        # Keep only the call we answered, so every tool call has its result.
        messages = messages + [dict(message, tool_calls=calls[:1]),
                               {"role": "tool", "tool_call_id": calls[0]["id"], "content": outcome}]
    return {"rounds": 2, "failed": outcome}


args = json.load(sys.stdin)
before = copy.deepcopy(args)
try:
    max_notes, max_chars = args.get("max_notes", 50), args.get("max_chars", 200)
    if "tool" in args:
        result = auto_memory_tool(max_notes, max_chars)
    elif "prompt" in args:
        result = memory_prompt(args["prompt"])
    elif "messages" in args:
        result = run_model(args["messages"], args["path"], from_env())
    else:
        result = auto_memory(args["path"], args["arguments"], max_notes=max_notes, max_chars=max_chars)
    out = {"result": result} if args == before else {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
