# hooks - run the user's shell commands before or after a tool call, and turn what they report into a decision.
#
#   hooks = [{"event": "PreToolUse", "matcher": "shell", "command": "sh .agent/no-push.sh", "timeout": 10}]
#   verdict = run_hooks("PreToolUse", call["name"], call["arguments"], hooks, cwd="/home/me/project")
#   # "block": do not run the tool, send verdict["reason"] back as its result
#
# Returns {"decision": "continue" | "block", "reason", "context", "notes", "ran"}. Raises HooksError. POSIX only.
# Independent reference code. Not the source of any product.

import json
import os
import signal
import subprocess
import threading

EVENTS = ("PreToolUse", "PostToolUse")
MAX_HOOKS = 20  # each hook is a process on every tool call, so a longer list is surely a mistake
DEFAULT_TIMEOUT = 60  # seconds
MAX_TIMEOUT = 600
BLOCK_CODE = 2  # the exit code that blocks, as Claude Code, Codex CLI and Gemini CLI document it
GRACE = 1.0  # seconds to wait for the pipes to close once the hook has ended
CHUNK = 65536
SPACE = " \t\r\n"
NO_REASON = "A {} hook blocked this and gave no reason."
CUT = "\n[... cut at {} bytes]"
SHAPE = ('hook {} must be {{"event": "PreToolUse" or "PostToolUse", "command": text, '
         '"matcher": text (optional), "timeout": 1 to 600 seconds (optional)}}')


class HooksError(Exception):
    pass


def run_hooks(event, tool_name, arguments, hooks, cwd, result=None, max_bytes=10000):
    # 1. Check the arguments and every hook, so a typo fails at once and not only when its tool comes up.
    if event not in EVENTS:
        raise HooksError('run_hooks: event must be "PreToolUse" or "PostToolUse"')
    if event == "PostToolUse" and not isinstance(result, str):
        raise HooksError("run_hooks: a PostToolUse event needs the tool's result as text")
    if type(max_bytes) is not int or max_bytes < 1:
        raise HooksError("run_hooks: max_bytes must be at least 1")
    if len(hooks) > MAX_HOOKS:
        raise HooksError("run_hooks: at most %d hooks are allowed, not %d" % (MAX_HOOKS, len(hooks)))
    for number, hook in enumerate(hooks, 1):
        check_hook(number, hook)
    if not os.path.isdir(cwd):
        raise HooksError("run_hooks: the directory " + str(cwd) + " does not exist")

    # 2. The event as one JSON object, sent to every hook on its stdin.
    data = event_json(event, tool_name, arguments, result).encode("utf-8")

    # 3. Pick the hooks for this event whose matcher fits the tool, in list order.
    contexts, notes, ran = [], [], 0
    for number, hook in enumerate(hooks, 1):
        if hook["event"] != event or not matches(hook.get("matcher", ""), tool_name):
            continue
        ran += 1
        # 4. Run each one with the event on stdin, a timeout, and its output capped.
        timeout = hook.get("timeout", DEFAULT_TIMEOUT)
        code, out, err = run_command(hook["command"], data, cwd, timeout, max_bytes)
        # 5. Judge what it did. Exit code 2 or a JSON block ends the run; context is kept; failures are noted.
        label = 'hook %d ("%s")' % (number, hook["command"])
        reason, context, note = judge(event, label, timeout, code, out, err, max_bytes)
        contexts += [context] if context else []
        notes += [note] if note else []
        if reason:
            return verdict("block", reason, contexts, notes, ran)
    return verdict("continue", "", contexts, notes, ran)


def check_hook(number, hook):
    ok = isinstance(hook, dict) and hook.get("event") in EVENTS and isinstance(hook.get("command"), str) \
        and hook["command"].strip(SPACE) != "" and isinstance(hook.get("matcher", ""), str)
    timeout = hook.get("timeout", DEFAULT_TIMEOUT) if ok else 0
    if type(timeout) is not int or not 1 <= timeout <= MAX_TIMEOUT:
        raise HooksError("run_hooks: " + SHAPE.format(number))


def event_json(event, tool_name, arguments, result):
    # Arguments that form a JSON object go in as the model wrote them; anything else goes in as a string.
    text = arguments.strip(SPACE) or "{}"  # some local models send "" for a tool without arguments
    try:
        parsed = json.loads(text, parse_constant=reject)
    except ValueError:
        parsed = None
    tool_input = text if isinstance(parsed, dict) else as_json(arguments)
    body = '{"hook_event_name":' + as_json(event) + ',"tool_name":' + as_json(tool_name) + ',"tool_input":' + tool_input
    return body + (',"tool_response":' + as_json(result) if event == "PostToolUse" else "") + "}"


def matches(matcher, tool_name):
    # "" or "*" is every tool, "a|b" is either name, and a name ending in * matches by prefix, as in "mcp__*".
    if matcher in ("", "*"):
        return True
    return any(tool_name == name or (name.endswith("*") and tool_name.startswith(name[:-1]))
               for name in matcher.split("|"))


def judge(event, label, timeout, code, out, err, max_bytes):
    # (block reason, context, note) for one hook. Only exit code 2 or a "block" decision stops the tool.
    if code is None:
        return "", "", label + " took longer than its %d-second timeout and was stopped, so it was ignored." % timeout
    if code < 0:
        return "", "", label + " could not be started, so it was ignored."
    said = (err[0] + (CUT.format(max_bytes) if err[1] else "")).strip(SPACE)
    if code == BLOCK_CODE:
        return said or NO_REASON.format(event), "", ""
    if code != 0:
        said = " It said: " + said if said else ""
        return "", "", label + " failed with exit code %d, so it was ignored." % code + said
    if out[1]:
        return "", "", label + " printed more than %d bytes, so its output was ignored." % max_bytes
    if not out[0].strip(SPACE):
        return "", "", ""
    try:
        reply = json.loads(out[0], parse_constant=reject)
    except ValueError:
        reply = None
    if not isinstance(reply, dict):
        return "", "", label + " printed something that is not a JSON object, so its output was ignored."
    context = reply.get("additionalContext")
    context = context.strip(SPACE) if isinstance(context, str) else ""
    reason = reply.get("reason")
    reason = reason.strip(SPACE) if isinstance(reason, str) else ""
    decision = reply.get("decision")
    if decision in ("block", "deny"):
        return reason or NO_REASON.format(event), context, ""
    if decision is not None:
        return "", context, label + ' gave a decision other than "block" or "deny", so the decision was ignored.'
    return "", context, ""


def run_command(command, data, cwd, timeout, max_bytes):
    # (exit code, stdout, stderr) of one hook. The code is None after a timeout and -1 if it could not start.
    try:
        proc = subprocess.Popen(["/bin/sh", "-c", command], cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, process_group=0)
    except (OSError, ValueError):  # ValueError: a command with a NUL byte in it
        return -1, ("", False), ("", False)
    out, err = {"bytes": bytearray(), "total": 0}, {"bytes": bytearray(), "total": 0}
    threads = (threading.Thread(target=feed, args=(proc.stdin, data), daemon=True),
               threading.Thread(target=drain, args=(proc.stdout, out, max_bytes), daemon=True),
               threading.Thread(target=drain, args=(proc.stderr, err, max_bytes), daemon=True))
    for thread in threads:
        thread.start()
    try:
        proc.wait(timeout)
        timed_out = False
    except subprocess.TimeoutExpired:
        timed_out = True
    stop_group(proc.pid)  # the hook after a timeout, or whatever it left running in the background
    proc.wait()
    for thread in threads:
        thread.join(GRACE)  # a process that left the group may hold a pipe open
    code = proc.returncode
    return (None if timed_out else 128 - code if code < 0 else code), as_text(out, max_bytes), as_text(err, max_bytes)


def feed(pipe, data):
    try:
        with pipe:  # closing flushes, and closes the pipe even if the flush fails
            pipe.write(data)
    except BrokenPipeError:
        return  # the hook ended without reading all of its input, which is allowed


def drain(pipe, kept, max_bytes):
    # Keep the first max_bytes bytes. Read the rest too, so a hook that prints a lot is never stuck writing.
    with pipe:
        size = 1
        while size > 0:  # ends at end of file, which comes at the latest when the group is stopped
            chunk = os.read(pipe.fileno(), CHUNK)
            size = len(chunk)
            kept["bytes"] += chunk[:max_bytes - len(kept["bytes"])]
            kept["total"] += size


def as_text(kept, max_bytes):
    return bytes(kept["bytes"]).decode("utf-8", "replace"), kept["total"] > max_bytes


def stop_group(pid):
    try:
        os.killpg(pid, signal.SIGKILL)  # the group id is the shell's pid (process_group=0)
    except (ProcessLookupError, PermissionError):
        return  # nothing was left in the group


def reject(name):
    raise ValueError("not JSON: " + name)  # NaN and Infinity, which Python alone accepts


def as_json(value):
    return json.dumps(value, ensure_ascii=False)


def verdict(decision, reason, contexts, notes, ran):
    return {"decision": decision, "reason": reason, "context": "\n".join(contexts), "notes": notes, "ran": ran}
