# fake_server - an OpenAI-compatible model that says exactly what you script, and logs every request.
#
#   python3 fake_server.py --port 8089 --script replies.json
#   server, state, base_url = start(replies=[{"content": "Hello"}])   # in-process, background thread
#
# POST /v1/chat/completions: next reply. POST /__script {"replies": [...]}: new script, log cleared.
# GET /__log: {"requests": [...], "remaining": n}. Reply forms: see README.md. Standard library only.
# Independent reference code. Not the source of any product.

import argparse
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class State:
    def __init__(self, replies=None):
        self.lock = threading.Lock()
        self.replies = list(replies or [])
        self.requests = []
        self.served = 0


def build_response(reply, index):
    # A scripted reply as a chat.completion body. raw_message is sent as written, to imitate server quirks.
    if "raw_message" in reply:
        message = reply["raw_message"]
        has_calls = bool(message.get("tool_calls"))
    else:
        message = {"role": "assistant", "content": reply.get("content", "")}
        calls = []
        for n, call in enumerate(reply.get("tool_calls", [])):
            arguments = json.dumps(call.get("arguments", {}), separators=(",", ":"), ensure_ascii=False)
            calls.append({"id": call.get("id", "call_%d_%d" % (index, n)), "type": "function",
                          "function": {"name": call["name"], "arguments": arguments}})
        if calls:
            message["tool_calls"] = calls
        has_calls = bool(calls)
    finish = reply.get("finish_reason", "tool_calls" if has_calls else "stop")
    response = {"id": "fake-%d" % index, "object": "chat.completion", "model": "fake",
                "choices": [{"index": 0, "message": message, "finish_reason": finish}]}
    if "usage" in reply:
        response["usage"] = reply["usage"]
    return response


def make_handler(state):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # keep test output quiet

        def send_json(self, status, payload):
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def read_json(self):
            length = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(length).decode("utf-8") or "{}")

        def do_GET(self):
            if self.path != "/__log":
                return self.send_json(404, {"error": "not found"})
            with state.lock:
                self.send_json(200, {"requests": state.requests, "remaining": len(state.replies)})

        def do_POST(self):
            if self.path == "/__script":
                replies = list(self.read_json().get("replies", []))
                with state.lock:
                    state.replies, state.requests, state.served = replies, [], 0
                return self.send_json(200, {"ok": True})
            if not self.path.endswith("/chat/completions"):
                return self.send_json(404, {"error": "not found"})
            request = self.read_json()
            with state.lock:
                state.requests.append(request)
                reply = state.replies.pop(0) if state.replies else None
                state.served += 1
                index = state.served
            if reply is None:
                self.send_json(500, {"error": "fake server: the script has no more replies"})
            elif "status" in reply:
                self.send_json(reply["status"], {"error": reply.get("error", "scripted error")})
            else:
                self.send_json(200, build_response(reply, index))

    return Handler


def start(port=0, replies=None):
    # Serve on a background thread. Returns (server, state, base_url); port 0 picks a free port.
    state = State(replies)
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(state))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, state, "http://127.0.0.1:%d/v1" % server.server_address[1]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="A scripted OpenAI-compatible model for tests.")
    parser.add_argument("--port", type=int, default=8089)
    parser.add_argument("--script", help="JSON file holding a list of replies")
    args = parser.parse_args()
    script = json.load(open(args.script)) if args.script else []
    print("fake model listening at", start(args.port, script)[2])
    try:
        threading.Event().wait()
    except KeyboardInterrupt:  # rule: allow R7 because Ctrl-C is how the server is stopped
        pass
