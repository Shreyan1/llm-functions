# Test driver: reads a scenario input on stdin, runs the scripted MCP server, calls its tools, prints the result.
#
# Two kinds of input. "plan" tells test/mcp_server.py how to behave (see that file), so no real server is needed.
#   {"plan", "server"?, "command"?, "env"?, "timeout"?, "max_line_bytes"?, "max_chars"?, "calls"?}
#       connect, run each call {"name", "arguments"} in turn, close; report the tools, results and how it closed
#   {"plan", "task"}   give the model the server's tools and a task; run its calls for up to four rounds

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from llm import from_env  # noqa: E402
from mcp import McpError, mcp_call, mcp_close, mcp_connect  # noqa: E402

SYSTEM = "You are a helpful assistant. Use the tools to look things up. Answer in one short sentence."


def call_tool(session, name, arguments, max_chars):
    # One call: {"text"} or {"failed"} with the error text, which is written for the model.
    try:
        return {"text": mcp_call(session, name, arguments, max_chars=max_chars)}
    except McpError as e:
        return {"failed": str(e)}


def run_live(task, session, llm):
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": task}]
    called = []
    for _ in range(4):
        message = llm(messages, session["tools"])["message"]
        calls = message.get("tool_calls") or []
        if not calls:
            return {"answer": message["content"], "called": called}
        messages = messages + [message]
        for call in calls:
            called.append(call["function"]["name"])
            outcome = call_tool(session, call["function"]["name"], call["function"]["arguments"], 10000)
            messages.append({"role": "tool", "tool_call_id": call["id"],
                             "content": outcome.get("text", outcome.get("failed"))})
    return {"answer": "", "called": called}


args = json.load(sys.stdin)
before = copy.deepcopy(args)
try:
    command = args.get("command", ["python3", str(HERE / "mcp_server.py"), json.dumps(args.get("plan", {}))])
    session = mcp_connect(args.get("server", "demo"), command, env=args.get("env"),
                          timeout=args.get("timeout", 10), max_line_bytes=args.get("max_line_bytes", 1048576))
    if "task" in args:
        result = run_live(args["task"], session, from_env())
    else:
        result = {"version": session["version"], "tools": session["tools"], "skipped": session["skipped"],
                  "results": [call_tool(session, c["name"], c["arguments"], args.get("max_chars", 10000))
                              for c in args.get("calls", [])]}
    result["closed"] = mcp_close(session)
    out = {"result": result} if args == before else {"error": "driver: the function changed its input"}
except McpError as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
