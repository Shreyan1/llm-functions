# A scripted MCP server for the tests: speaks newline-delimited JSON-RPC on stdin and stdout, standard library only.
#
#   python3 mcp_server.py '{"era": "legacy", "pages": [[{"name": "echo"}]], "results": {"echo": {...}}}'
#
# The plan (first argument) says how to behave:
#   era       "legacy" (refuses server/discover, then initialize), "silent" (legacy, never answers server/discover),
#             or "modern" (answers server/discover, refuses initialize)
#   supported versions a modern server lists (default ["2026-07-28"]); version: what a legacy server answers
#   capabilities  what the server announces (default {"tools": {}})
#   pages     the tools/list pages, each a list of tools
#   results   tool name -> a tools/call result, or {"rpc_error": {...}}, {"env": "NAME"}, {"echo": true},
#             {"hang": true} (never answers) or {"crash": "text for stderr"} (exits with code 3)
#   before    method -> lines to write before answering it: a string is written as it is, anything else as JSON
#   stderr    text written to stderr at start; crash_on_start: exit with code 1 at once
#   ignore_eof, ignore_term  keep running when stdin closes, and when SIGTERM comes
#   log       a file in the working directory: every message received, then <eof> or <SIGTERM>

import json
import os
import signal
import sys
import time

plan = json.loads(sys.argv[1])


def note(text):
    if plan.get("log"):
        with open(plan["log"], "a", encoding="utf-8") as f:
            f.write(text + "\n")


def write(line):
    sys.stdout.buffer.write(line.encode("utf-8") + b"\n")
    sys.stdout.buffer.flush()


def answer(rid, result=None, error=None):
    write(json.dumps({"jsonrpc": "2.0", "id": rid, "error": error} if error else
                     {"jsonrpc": "2.0", "id": rid, "result": result}, ensure_ascii=False))


def on_term(number, frame):
    note("<SIGTERM>")
    if not plan.get("ignore_term"):
        os._exit(0)  # at once: a busy machine can take longer than the client's grace period to unwind


def tools_call(rid, params):
    outcome = plan.get("results", {}).get(params.get("name"))
    if outcome is None:
        return answer(rid, error={"code": -32602, "message": "Unknown tool: " + str(params.get("name"))})
    if "crash" in outcome:
        sys.stderr.write(outcome["crash"] + "\n")
        sys.stderr.flush()
        os._exit(3)
    if "hang" in outcome:
        return None
    if "rpc_error" in outcome:
        return answer(rid, error=outcome["rpc_error"])
    if "env" in outcome:
        return answer(rid, {"content": [{"type": "text", "text": os.environ.get(outcome["env"], "(unset)")}]})
    if "echo" in outcome:
        text = json.dumps(params.get("arguments"), ensure_ascii=False, sort_keys=True)
        return answer(rid, {"content": [{"type": "text", "text": text}]})
    return answer(rid, outcome)


def handle(msg):
    method, rid, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
    era = plan.get("era", "legacy")
    for line in plan.get("before", {}).get(method, []):
        write(line if isinstance(line, str) else json.dumps(line, ensure_ascii=False))
    if method == "server/discover" and era == "modern":
        answer(rid, {"supportedVersions": plan.get("supported", ["2026-07-28"]),
                     "capabilities": plan.get("capabilities", {"tools": {}}),
                     "_meta": {"io.modelcontextprotocol/serverInfo": {"name": "scripted", "version": "1.0.0"}}})
    elif method == "server/discover" and era == "silent":
        return
    elif method == "initialize" and era != "modern":
        answer(rid, {"protocolVersion": plan.get("version", params.get("protocolVersion")),
                     "capabilities": plan.get("capabilities", {"tools": {}}),
                     "serverInfo": {"name": "scripted", "version": "1.0.0"}})
    elif method == "tools/list":
        pages = plan.get("pages", [[]])
        page = int(params.get("cursor", "page-0")[5:])
        result = {"tools": pages[page]}
        if page + 1 < len(pages):
            result["nextCursor"] = "page-" + str(page + 1)
        answer(rid, result)
    elif method == "tools/call":
        tools_call(rid, params)
    else:
        answer(rid, error={"code": -32601, "message": "Method not found: " + str(method)})


signal.signal(signal.SIGTERM, on_term)
if plan.get("stderr"):
    sys.stderr.write(plan["stderr"] + "\n")
    sys.stderr.flush()
if plan.get("crash_on_start"):
    sys.exit(1)
for raw in sys.stdin.buffer:
    message = json.loads(raw)
    note(json.dumps(message, ensure_ascii=False, separators=(",", ":")))
    if "method" in message and "id" in message:
        handle(message)
note("<eof>")
if plan.get("ignore_eof"):
    time.sleep(20)
