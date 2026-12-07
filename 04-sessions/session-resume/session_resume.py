# session_resume - save a conversation to a file as it happens, and load it back.
#   append_message("session.jsonl", {"role": "user", "content": "Hello"})   # after every new message
#   append_compaction("session.jsonl", compacted_messages)                  # after compacting
#   loaded = load_session("session.jsonl")      # {"messages": [...], "repairs": ["...", ...]}
# The file is JSON Lines: one JSON object per line, only ever appended to. No model is called.
# Independent reference code. Not the source of any product.

import json
import os

INTERRUPTED = (
    "Interrupted: the program stopped before this tool call finished, "
    "so whether it worked is unknown. Check before assuming it succeeded."
)
DROPPED = "Dropped a tool result (%s) because no tool call asked for it."


class SessionResumeError(Exception):
    pass


def append_message(path, message):
    if not isinstance(message, dict):
        raise SessionResumeError("session_resume: a message must be an object")
    append_record(path, {"type": "message", "message": message})


def append_compaction(path, messages):
    if not isinstance(messages, list):
        raise SessionResumeError("session_resume: a compaction needs a list of messages")
    append_record(path, {"type": "compaction", "messages": messages})


def append_record(path, record):
    # 1. If a crash cut the last write, the file ends without a newline: start a new line.
    #    The cut-off fragment stays in the file; load_session skips it and says so.
    line = json.dumps(record, separators=(",", ":"), ensure_ascii=False) + "\n"
    with open(path, "ab+") as f:
        size = f.seek(0, 2)
        if size > 0:
            f.seek(size - 1)
            if f.read(1) != b"\n":
                line = "\n" + line
        # 2. One write call, so a crash can only damage this last line.
        f.write(line.encode("utf-8"))


def load_session(path):
    # 1. Read and decode (a cut multi-byte character harms only its own line).
    if not os.path.exists(path):
        raise SessionResumeError("session_resume: no transcript file at " + path)
    with open(path, "rb") as f:
        lines = f.read().decode("utf-8", errors="replace").split("\n")
    rows = [(n, text) for n, text in enumerate(lines, start=1) if text.strip(" \t\r")]

    # 2. Replay the records. A compaction record replaces everything before it.
    messages, repairs = [], []
    for n, text in rows:
        try:
            record = json.loads(text)
        except ValueError:
            repairs.append("Skipped line %d because it is not valid JSON." % n)   # a torn write, or an edit
            continue
        kind = record.get("type") if isinstance(record, dict) else None
        if kind == "message" and isinstance(record.get("message"), dict):
            messages.append(record["message"])
        elif kind == "compaction" and isinstance(record.get("messages"), list):
            messages = list(record["messages"])
        else:
            repairs.append("Skipped line %d because it is not a record this version understands." % n)

    # 3. Pair tool calls with their results.
    return {"messages": pair_tool_calls(messages, repairs), "repairs": repairs}


def pair_tool_calls(messages, repairs):
    # One pass; the final None flushes the last calls.
    out, pending = [], {}
    for m in messages + [None]:
        if m is not None and m.get("role") == "tool":
            call_id = m.get("tool_call_id")
            if call_id in pending:
                del pending[call_id]
                out.append(m)
            else:
                repairs.append(DROPPED % call_id)
            continue
        # A call still waiting means the program stopped mid-tool: say so, so the
        # model does not assume it worked.
        for call_id, call in pending.items():
            repairs.append("Added a result for the tool call %s (%s), which had none, saying it was interrupted."
                           % (call_id, call.get("function", {}).get("name", "unknown")))
            out.append({"role": "tool", "tool_call_id": call_id, "content": INTERRUPTED})
        pending = {}
        if m is None:
            break
        out.append(m)
        if m.get("role") == "assistant":
            for call in m.get("tool_calls") or []:
                pending.setdefault(call.get("id"), call)     # a repeated id counts once
    return out
