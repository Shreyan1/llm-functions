# branch - copy a saved session up to a chosen message into a new session file.
#   out = branch("session.jsonl", "try-b.jsonl", 6)   # keep messages 0 to 5, as load_session numbers them
#   messages = out["messages"]                          # carry on in the branch with append_message
#   print(out["repairs"])                               # what loading the source had to repair
# Same JSON Lines format as session-resume. The source is only read; the target must not exist yet.
# Independent reference code. Not the source of any product.

import json
import os

INTERRUPTED = (
    "Interrupted: the program stopped before this tool call finished, "
    "so whether it worked is unknown. Check before assuming it succeeded."
)
DROPPED = "Dropped a tool result (%s) because no tool call asked for it."
ADDED = "Added a result for the tool call %s (%s), which had none, saying it was interrupted."


class BranchError(Exception):
    pass


def branch(source, target, keep):
    if keep < 0:
        raise BranchError("branch: keep must be 0 or more")
    # 1. Read the source and decode it (a cut multi-byte character harms only its own line).
    if not os.path.exists(source):
        raise BranchError("branch: no transcript file at " + source)
    with open(source, "rb") as f:
        lines = f.read().decode("utf-8", errors="replace").split("\n")

    # 2. Replay the records as session-resume does. A compaction record replaces everything before it.
    messages, repairs = [], []
    for n, text in enumerate(lines, start=1):
        if not text.strip(" \t\r"):
            continue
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

    # 3. Pair tool calls with their results, so message numbers match what load_session returns.
    messages = pair_tool_calls(messages, repairs)

    # 4. Cut. A result only makes sense next to its call, so move back until the cut is not between them.
    if keep > len(messages):
        raise BranchError("branch: keep is %d but the session has only %d messages" % (keep, len(messages)))
    cut = keep
    while 0 < cut < len(messages) and messages[cut].get("role") == "tool":
        cut -= 1
    kept = messages[:cut]

    # 5. Write one compaction record that also names the source. Mode "x" refuses an existing file,
    #    and one write call means a crash leaves at most one torn line.
    record = {"type": "compaction", "messages": kept, "branch": {"source": source, "kept": cut}}
    line = json.dumps(record, separators=(",", ":"), ensure_ascii=False) + "\n"
    try:
        with open(target, "xb") as f:
            f.write(line.encode("utf-8"))
    except FileExistsError:
        raise BranchError("branch: a file already exists at " + target) from None
    return {"messages": kept, "repairs": repairs}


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
            repairs.append(ADDED % (call_id, call.get("function", {}).get("name", "unknown")))
            out.append({"role": "tool", "tool_call_id": call_id, "content": INTERRUPTED})
        pending = {}
        if m is None:
            break
        out.append(m)
        if m.get("role") == "assistant":
            for call in m.get("tool_calls") or []:
                pending.setdefault(call.get("id"), call)     # a repeated id counts once
    return out
