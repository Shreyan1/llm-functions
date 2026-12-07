# Test driver: maps a level to request fields; with "messages", also sends one request with those fields
# merged in (to the fake model, or a real one), and checks the reply with check_reply.

import copy
import json
import os
import pathlib
import sys
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from effort import check_reply, effort  # noqa: E402
from llm import normalise  # noqa: E402

args = json.load(sys.stdin)
before = copy.deepcopy(args)
try:
    settings = effort(args["level"], args["server"], args["max_output"],
                      answer_tokens=args.get("answer_tokens", 1024),
                      thinking_mode=args.get("thinking_mode", "optional"))
    result = {"settings": settings}
    if "messages" in args:
        # The client sends a fixed body, so the driver posts its own with the fields merged in.
        body = {"model": os.environ.get("LLM_MODEL", "local"), "messages": args["messages"], "temperature": 0,
                "stream": False, **settings["fields"]}
        url = os.environ.get("LLM_BASE_URL", "http://localhost:8080/v1").rstrip("/") + "/chat/completions"
        request = urllib.request.Request(url, json.dumps(body).encode("utf-8"), {"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=600) as response:
            reply = normalise(json.loads(response.read().decode("utf-8")), {"calls": 0})
        check_reply(reply)
        result["reply"] = reply
    out = {"result": result}
    if args != before:
        out = {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
