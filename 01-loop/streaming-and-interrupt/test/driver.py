# Test driver: feeds read_stream a scripted list of chunks (or, with "request", a real streamed reply).
# Prints the reply, every piece shown live, how many reads were made and whether the stream was closed.

import copy
import json
import os
import pathlib
import sys
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent)]

from streaming_and_interrupt import read_stream  # noqa: E402

args = json.load(sys.stdin)
before = copy.deepcopy(args)
seen = {"reads": 0, "closed": False}
pieces = []


def scripted_chunks():
    # The chunks as bytes; with chunk_size, the same bytes cut every chunk_size bytes, even inside a character.
    data = [c.encode("utf-8") for c in args.get("chunks", [])]
    size = args.get("chunk_size")
    if size:
        whole = b"".join(data)
        data = [whole[i:i + size] for i in range(0, len(whole), size)]
    return data


def open_stream():
    # Live cases: a real request with "stream": true. Returns (read, close).
    if "request" not in args:
        chunks = scripted_chunks()

        def read():
            seen["reads"] += 1
            if seen["reads"] > args.get("fail_after", 1_000_000):
                raise OSError("fake_stream: the connection was reset")
            return chunks[seen["reads"] - 1] if seen["reads"] <= len(chunks) else b""

        return read, lambda: seen.update(closed=True)
    base = os.environ.get("LLM_BASE_URL", "http://localhost:8080/v1").rstrip("/")
    body = {"model": os.environ.get("LLM_MODEL", "local"), "messages": args["request"], "temperature": 0,
            "stream": True}
    headers = {"Content-Type": "application/json"}
    if os.environ.get("LLM_API_KEY"):
        headers["Authorization"] = "Bearer " + os.environ["LLM_API_KEY"]
    response = urllib.request.urlopen(urllib.request.Request(
        base + "/chat/completions", json.dumps(body).encode("utf-8"), headers), timeout=600)

    def read():
        seen["reads"] += 1
        return response.read1()

    def close():
        seen["closed"] = True
        response.close()

    return read, close


try:
    read, close = open_stream()
    reply = read_stream(
        read, close,
        on_text=lambda kind, text: pieces.append([kind, text]),
        should_stop=lambda: seen["reads"] >= args.get("stop_after", 1_000_000),
        max_bytes=args.get("max_bytes", 10_000_000),
        max_chunks=args.get("max_chunks", 100_000),
    )
    shown = "".join(text for kind, text in pieces if kind == "content")
    result = {"reply": reply, "pieces": pieces, "reads": seen["reads"], "closed": seen["closed"]}
    if "request" in args:  # a real reply is long: report whether the live pieces add up to the content
        result = {"reply": reply, "shown_matches": shown == reply["message"]["content"], "closed": seen["closed"]}
    out = {"result": result}
    if args != before:
        out = {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
