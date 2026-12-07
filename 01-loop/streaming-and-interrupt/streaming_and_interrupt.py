# streaming_and_interrupt - read a streamed chat reply piece by piece, show it live, stop it on request.
#
#   with urllib.request.urlopen(request) as response:        # a request sent with "stream": true
#       reply = read_stream(response.read1, response.close, on_text=show, should_stop=stop.is_set)
#   print(reply["finish_reason"])                            # "interrupted" if should_stop fired
#
# read() -> bytes (b"" at the end), close() ends the stream, on_text(kind, text) with kind "content" or
# "reasoning". Returns {"message", "usage", "finish_reason", "reasoning"}, the client's reply shape.
# Independent reference code. Not the source of any product.

import json

NO_EVENTS = "read_stream: no server-sent events arrived, so the server may not support streaming"
ENDED_EARLY = "read_stream: the stream ended before the reply was finished"


class StreamError(Exception):
    pass


def read_stream(read, close, on_text=None, should_stop=None, max_bytes=10_000_000, max_chunks=100_000):
    if max_bytes < 1:
        raise StreamError("read_stream: max_bytes must be 1 or more")
    if max_chunks < 1:
        raise StreamError("read_stream: max_chunks must be 1 or more")
    state = {"content": [], "reasoning": [], "calls": [], "index": {}, "finish": None, "usage": None, "events": 0}
    try:
        interrupted = collect(read, state, on_text, should_stop, max_bytes, max_chunks)
    finally:
        close()  # 6. Close on every way out, so the server stops generating for a reader who left
    return build_reply(state, interrupted)


def collect(read, state, on_text, should_stop, max_bytes, max_chunks):
    # Reads until [DONE], the end of the stream or a stop request. Returns True when stopped.
    pending, total = [], 0
    for _ in range(max_chunks):
        # 1. Read one chunk, then check for a stop request before using it.
        chunk = read()
        if should_stop is not None and should_stop():
            return True
        total += len(chunk)
        if total > max_bytes:
            raise StreamError("read_stream: the stream passed the limit of %d bytes" % max_bytes)

        # 2. Cut out complete lines; a piece without its newline waits for the next chunk.
        pending.append(chunk or b"\n")  # the end of the stream also ends a last line
        if b"\n" not in pending[-1]:
            continue
        *lines, rest = b"".join(pending).split(b"\n")
        pending = [rest]
        for line in lines:
            if handle_line(line.decode("utf-8", "replace").removesuffix("\r"), state, on_text):
                return False

        # 5. The stream ended without [DONE]: complete only if a finish_reason arrived.
        if not chunk:
            if state["finish"] is None:
                raise StreamError(ENDED_EARLY if state["events"] else NO_EVENTS)
            return False
    raise StreamError("read_stream: the stream passed the limit of %d chunks" % max_chunks)


def handle_line(line, state, on_text):
    # One line of the event stream. Returns True at [DONE].
    # 3. Only data lines matter: blank lines, ": ping" comments and other fields carry no reply.
    if not line.startswith("data:"):
        return False
    payload = line[5:].strip()
    if payload == "[DONE]":
        return True
    try:
        event = json.loads(payload)
    except ValueError:
        return False  # not JSON, such as a stray keep-alive word: skip it
    if not isinstance(event, dict):
        return False
    state["events"] += 1

    # An error object sent mid-stream ends the read with the server's own message.
    error = event.get("error")
    if error is not None:
        message = error.get("message") if isinstance(error, dict) else error
        if not isinstance(message, str):
            message = json.dumps(error, separators=(",", ":"), ensure_ascii=False)
        raise StreamError("read_stream: the server sent an error: " + message[:500])

    # 4. Merge the event: usage, finish_reason, text pieces (shown live), tool-call pieces.
    usage = event.get("usage")
    if isinstance(usage, dict) and type(usage.get("prompt_tokens")) is int:
        completion = usage.get("completion_tokens")
        state["usage"] = {"prompt_tokens": usage["prompt_tokens"],
                          "completion_tokens": completion if type(completion) is int else 0}
    choices = event.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return False  # a usage-only chunk has no choices
    finish = choices[0].get("finish_reason")
    if isinstance(finish, str) and finish:
        state["finish"] = finish
    delta = choices[0].get("delta")
    delta = delta if isinstance(delta, dict) else {}
    thinking = delta.get("reasoning_content")  # llama.cpp and DeepSeek; newer vLLM says "reasoning"
    thinking = thinking if isinstance(thinking, str) and thinking else delta.get("reasoning")
    for kind, text in (("reasoning", thinking), ("content", delta.get("content"))):
        if isinstance(text, str) and text:
            state[kind].append(text)
            if on_text is not None:
                on_text(kind, text)
    calls = delta.get("tool_calls")
    for call in calls if isinstance(calls, list) else []:
        if isinstance(call, dict):
            merge_call(call, state)
    return False


def merge_call(call, state):
    # A tool call arrives in pieces: id and name once, arguments a few characters at a time.
    calls, index = state["calls"], call.get("index")
    function = call.get("function") if isinstance(call.get("function"), dict) else {}
    call_id = call.get("id") if isinstance(call.get("id"), str) else ""
    if type(index) is int:
        position = state["index"].setdefault(index, len(calls))
    else:  # some servers leave out index: a piece with an id starts a call, one without continues the last
        position = len(calls) if call_id or not calls else len(calls) - 1
    if position == len(calls):
        calls.append({"id": "", "name": "", "arguments": []})
    entry = calls[position]
    entry["id"] = entry["id"] or call_id  # some servers repeat id and name, so keep the first
    name = function.get("name")
    entry["name"] = entry["name"] or (name if isinstance(name, str) else "")
    arguments = function.get("arguments")
    if isinstance(arguments, str):
        entry["arguments"].append(arguments)
    elif arguments is not None:  # sent whole, as an object
        entry["arguments"].append(json.dumps(arguments, separators=(",", ":"), ensure_ascii=False))


def build_reply(state, interrupted):
    # 7. The reply in the client's shape. A stopped reply keeps its text and drops every tool call.
    message = {"role": "assistant", "content": "".join(state["content"])}
    reasoning = "".join(state["reasoning"])
    if interrupted:  # the last call may be cut off, and the user asked for nothing more to run
        return {"message": message, "usage": state["usage"], "finish_reason": "interrupted", "reasoning": reasoning}
    finish = state["finish"] or "stop"
    tool_calls = [{"id": c["id"] or "call_%d" % (n + 1), "type": "function",
                   "function": {"name": c["name"], "arguments": "".join(c["arguments"]) or "{}"}}
                  for n, c in enumerate(state["calls"])]
    if tool_calls:
        message["tool_calls"] = tool_calls
        finish = finish if finish == "length" else "tool_calls"  # some servers say "stop" after a call
    return {"message": message, "usage": state["usage"], "finish_reason": finish, "reasoning": reasoning}
