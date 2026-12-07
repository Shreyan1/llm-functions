# mcp - a minimal Model Context Protocol client over stdio, so an agent can use the tools of any MCP server.
#
#   session = mcp_connect("files", ["npx", "-y", "@modelcontextprotocol/server-filesystem", "/my/project"])
#   reply = llm(messages, session["tools"])                    # tools named mcp__files__read_file and so on
#   text = mcp_call(session, call["function"]["name"], call["function"]["arguments"])
#   mcp_close(session)                                         # -> "exited", "terminated" or "killed"
#
# mcp_connect returns a session dict; mcp_call returns text for the model. Raises McpError. No model calls.
# Independent reference code. Not the source of any product.

import json
import os
import queue
import signal
import subprocess
import threading
import time

PROTOCOL = "2026-07-28"  # the current spec: no handshake, every request carries its version in _meta
LEGACY = "2025-11-25"  # the newest version that starts with an initialize handshake
LEGACY_OK = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")  # the tools part is the same in all four
CLIENT = "llm-functions-mcp"
DEFAULT_TIMEOUT = 60  # seconds per request
PROBE_SECONDS = 5  # an older server may never answer server/discover
GRACE = 2  # seconds to wait at each step of shutdown, and for stderr to close
MAX_LINE_BYTES = 1048576  # one message; a longer line is dropped
MAX_PAGES = 20  # of tools/list
MAX_NAME = 64  # the longest function name OpenAI-style APIs accept
MAX_DESCRIPTION = 2000  # characters of a tool description
STDERR_BYTES = 2000  # the end of the server's stderr, kept for error messages
QUEUE_LINES = 16  # lines read ahead; the server waits when the queue is full
CHUNK = 65536
STOPPED = "mcp: server {} has stopped, so its tools cannot be used."
TOO_LONG = "too long"  # put in the line queue in place of a dropped line


class McpError(Exception):
    pass


def mcp_connect(name, command, env=None, timeout=DEFAULT_TIMEOUT, max_line_bytes=MAX_LINE_BYTES):
    # 1. Check the arguments.
    if not isinstance(name, str) or not name.strip():
        raise McpError("mcp: the server name is empty.")
    if not isinstance(command, list) or not command or not all(isinstance(c, str) and c for c in command):
        raise McpError("mcp: the command must be a list of strings, the program first.")
    if type(timeout) is not int or timeout < 1:
        raise McpError("mcp: timeout must be a whole number of seconds, at least 1.")
    if type(max_line_bytes) is not int or max_line_bytes < 1:
        raise McpError("mcp: max_line_bytes must be at least 1.")

    # 2. Start the server in its own process group, never through a shell, and read both outputs in threads.
    # env adds to the inherited environment, since servers often need PATH and HOME as well as a key.
    try:
        proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                env=None if env is None else dict(os.environ, **env), process_group=0)
    except OSError:
        raise McpError("mcp: could not start server " + name + " with " + command[0] + ".") from None
    s = {"name": name, "proc": proc, "lines": queue.Queue(QUEUE_LINES), "stderr": bytearray(), "next_id": 0,
         "timeout": timeout, "modern": True, "stopped": False, "version": "", "tools": [], "names": {},
         "skipped": []}
    threading.Thread(target=read_lines, args=(proc.stdout, s["lines"], max_line_bytes), daemon=True).start()
    s["stderr_reader"] = threading.Thread(target=read_tail, args=(proc.stderr, s["stderr"]), daemon=True)
    s["stderr_reader"].start()
    try:
        has_tools = handshake(s)
        if has_tools:
            list_tools(s)
    except McpError:
        mcp_close(s)
        raise
    return s


def handshake(s):
    # 3. Ask server/discover first. A current server answers it; an older one refuses it or stays silent.
    reply = request(s, "server/discover", {}, min(s["timeout"], PROBE_SECONDS)) or {}
    error = reply["error"] if isinstance(reply.get("error"), dict) else {}
    result = reply["result"] if isinstance(reply.get("result"), dict) else {}
    versions = result.get("supportedVersions")
    if "result" in reply or error.get("code") == -32022:  # -32022: a current server that wants another version
        s["version"] = PROTOCOL if isinstance(versions, list) and PROTOCOL in versions else ""
    else:
        # 4. An older server: the initialize handshake, then the initialized notification.
        s["modern"] = False
        result = call(s, "initialize", {"protocolVersion": LEGACY, "capabilities": {},
                                        "clientInfo": {"name": CLIENT, "version": "1.0.0"}})
        s["version"] = result["protocolVersion"] if result.get("protocolVersion") in LEGACY_OK else ""
    if not s["version"]:
        raise McpError("mcp: server " + s["name"] + " speaks none of the protocol versions this client knows.")
    if not s["modern"]:
        send(s, {"jsonrpc": "2.0", "method": "notifications/initialized"})
    return isinstance(result.get("capabilities"), dict) and "tools" in result["capabilities"]


def list_tools(s):
    # 5. List the tools page by page, and turn each into an OpenAI tool with a prefixed, cleaned name.
    prefix = "mcp__" + clean(s["name"]) + "__"
    cursor = None
    for _ in range(MAX_PAGES):
        page = call(s, "tools/list", {"cursor": cursor} if cursor else {})
        tools = page.get("tools")
        for tool in tools if isinstance(tools, list) else []:
            if not isinstance(tool, dict) or not isinstance(tool.get("name"), str) or not tool["name"]:
                s["skipped"].append("a tool without a name")
                continue
            name = (prefix + clean(tool["name"]))[:MAX_NAME]
            if name in s["names"]:
                s["skipped"].append(tool["name"] + ": its name is the same as another tool's once cleaned")
                continue
            schema = tool.get("inputSchema")
            params = dict(schema) if isinstance(schema, dict) and schema.get("type", "object") == "object" else {}
            params["type"] = "object"  # a template or grammar may expect an object schema
            if not isinstance(params.get("properties"), dict):
                params["properties"] = {}
            text = tool.get("description")
            description = text[:MAX_DESCRIPTION] if isinstance(text, str) else ""
            s["names"][name] = tool["name"]
            s["tools"].append({"type": "function",
                               "function": {"name": name, "description": description, "parameters": params}})
        cursor = page.get("nextCursor")
        if not isinstance(cursor, str) or not cursor:
            return


def mcp_call(session, name, arguments, max_chars=10000):
    # 1. Map the model's tool name back to the server's, and parse the arguments.
    tool = session["names"].get(name)
    if tool is None:
        raise McpError("mcp: server " + session["name"] + " has no tool called " + str(name) + ".")
    if type(max_chars) is not int or max_chars < 1:
        raise McpError("mcp: max_chars must be at least 1.")
    args = None
    if isinstance(arguments, str):
        try:
            args = json.loads(arguments) if arguments.strip() else {}  # small models send "" for no arguments
        except ValueError:
            args = None
    if not isinstance(args, dict):
        raise McpError("mcp: the arguments for " + name + " must be a JSON object.")

    # 2. Call the tool, then turn each content item into text.
    result = call(session, "tools/call", {"name": tool, "arguments": args})
    content = result.get("content")
    parts = [content_text(item) for item in (content if isinstance(content, list) else [])]
    if not parts and "structuredContent" in result:
        parts = [json.dumps(result["structuredContent"], separators=(",", ":"), ensure_ascii=False)]
    text = "\n".join(parts) if parts else "(the tool returned no content)"

    # 3. Cap the text, and mark a tool error so the model can read it and try again.
    if len(text) > max_chars:
        text = text[:max_chars] + "\n[... %d more characters not shown ...]" % (len(text) - max_chars)
    return "The tool reported an error:\n" + text if result.get("isError") is True else text


def content_text(item):
    # One content item as text. Only text reaches the model; other kinds are named, so it knows they exist.
    item = item if isinstance(item, dict) else {}
    kind = string(item.get("type"))
    resource = item["resource"] if isinstance(item.get("resource"), dict) else {}
    if kind == "text" and isinstance(item.get("text"), str):
        return item["text"]
    if kind == "resource" and isinstance(resource.get("text"), str):
        return resource["text"]
    if kind in ("image", "audio"):
        return "[" + kind + " " + string(item.get("mimeType")) + " not shown]"
    if kind == "resource_link":
        return "[link to resource " + string(item.get("uri")) + "]"
    if kind == "resource":
        return "[binary resource " + string(resource.get("uri")) + " not shown]"
    return "[content of type " + (kind or "unknown") + " not shown]"


def mcp_close(session):
    # 1. Close the server's input, then wait; then SIGTERM to the group, then SIGKILL, each with a grace period.
    proc = session["proc"]
    try:
        proc.stdin.close()
    except OSError:
        session["stopped"] = True  # it had gone already
    for how, sig in (("exited", None), ("terminated", signal.SIGTERM), ("killed", signal.SIGKILL)):
        try:
            if sig is not None:
                os.killpg(proc.pid, sig)  # the group, so whatever the server started stops too
        except (ProcessLookupError, PermissionError):
            sig = None  # the group has gone already
        try:
            proc.wait(GRACE)
            return how
        except subprocess.TimeoutExpired:
            continue
    proc.wait()
    return "killed"


def call(s, method, params):
    # A request that must succeed: no answer in time and a JSON-RPC error are both errors.
    reply = request(s, method, params, s["timeout"])
    if reply is None:
        seconds = s["timeout"]
        raise McpError("mcp: server %s did not answer %s within %d second%s." % (
            s["name"], method, seconds, "" if seconds == 1 else "s"))
    error = reply.get("error")
    if error is not None:
        message = error.get("message") if isinstance(error, dict) else None
        raise McpError("mcp: server " + s["name"] + " refused " + method + ": " +
                       (message if isinstance(message, str) else "no reason given"))
    return reply["result"] if isinstance(reply.get("result"), dict) else {}


def request(s, method, params, seconds):
    # Send one request and read lines until its answer comes. Returns the reply, or None after seconds.
    if s["stopped"]:
        raise McpError(STOPPED.format(s["name"]))
    s["next_id"] += 1
    rid = s["next_id"]
    if s["modern"]:
        params = dict(params, _meta={"io.modelcontextprotocol/protocolVersion": PROTOCOL,
                                     "io.modelcontextprotocol/clientCapabilities": {},
                                     "io.modelcontextprotocol/clientInfo": {"name": CLIENT, "version": "1.0.0"}})
    send(s, {"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            line = s["lines"].get(timeout=deadline - time.monotonic())
        except (queue.Empty, ValueError):  # ValueError: the deadline passed between the two clock reads
            break
        if line is None:
            s["stopped"] = True
            s["stderr_reader"].join(GRACE)  # so the error shows the last thing it wrote
            tail = bytes(s["stderr"]).decode("utf-8", "replace").rstrip("\r\n")
            raise McpError("mcp: server " + s["name"] + " stopped before it answered " + method + "." +
                           ("\nThe end of its stderr:\n" + tail if tail else ""))
        if line == TOO_LONG:
            raise McpError("mcp: server " + s["name"] + " sent a message too long to read while answering " +
                           method + ", so it was dropped.")
        try:
            msg = json.loads(line)
        except ValueError:
            continue  # a line that is not JSON, such as a log line printed to stdout by mistake
        if not isinstance(msg, dict):
            continue
        if "method" in msg and "id" in msg:  # a request from the server: answer ping, refuse the rest
            send(s, {"jsonrpc": "2.0", "id": msg["id"], "result": {}} if msg["method"] == "ping" else
                 {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "Method not found"}})
        elif "method" not in msg and type(msg.get("id")) is int and msg["id"] == rid:
            return msg
    send(s, {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": rid, "reason": "timeout"}})
    return None


def send(s, message):
    # Returns False if the server has gone; the end of its output then tells request, with its stderr.
    try:
        s["proc"].stdin.write(json.dumps(message, separators=(",", ":"), ensure_ascii=False).encode() + b"\n")
        s["proc"].stdin.flush()
        return True
    except (OSError, ValueError):  # ValueError: the pipe was closed already
        return False


def read_lines(pipe, lines, max_line_bytes):
    # Put each line in the queue; a line over max_line_bytes becomes TOO_LONG; None marks the end.
    line = b"\n"
    while len(line) > 0:
        line = pipe.readline(max_line_bytes + 1)
        if len(line) > max_line_bytes and not line.endswith(b"\n"):
            rest = line
            while len(rest) > 0 and not rest.endswith(b"\n"):  # skip the rest of the long line
                rest = pipe.readline(CHUNK)
            line = TOO_LONG
        lines.put(line if len(line) > 0 else None)


def read_tail(pipe, tail):
    # Keep only the last STDERR_BYTES, so a chatty server can neither block on a full pipe nor fill memory.
    chunk = b"\n"
    while len(chunk) > 0:
        chunk = os.read(pipe.fileno(), CHUNK)
        tail += chunk
        del tail[:-STDERR_BYTES]


def clean(text):
    # Tool names may hold only ASCII letters, digits, _ and -; anything else becomes _.
    return "".join(c if c.isascii() and (c.isalnum() or c in "_-") else "_" for c in text)


def string(value):
    return value if isinstance(value, str) else ""
