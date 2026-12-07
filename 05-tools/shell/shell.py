# shell - run one shell command for the model, with a timeout and capped output: a tool definition and its handler.
#
#   reply = llm(messages, [shell_tool()])                  # the definition the model reads
#   shell("pytest -q", cwd="/my/project")                  # -> "Exit code 1.\nOutput:\n..."
#   shell("npm run dev", cwd="/my/project", timeout=5)     # -> "Timed out after 5 seconds, ..."
#
# Returns a short text for the model: how the command ended, then its output. Raises ShellError. No model calls.
# Independent reference code. Not the source of any product.

import os
import signal
import subprocess
import threading


def shell_tool():
    return {
        "type": "function",
        "function": {
            "name": "shell",
            "description": (
                "Run a shell command in the project directory and get back its exit code and its output, "
                "with stdout and stderr together. Each call starts a new shell, so cd and variables do not "
                "carry over to the next call. The command gets no input, so anything that waits for typing "
                "ends at once. It is stopped at the timeout, together with every process it started, and "
                "anything it leaves running in the background is stopped when it ends, so do not start "
                "servers or watch modes. Long output is cut in the middle."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "The command to run, as you would type it."},
                    "timeout": {"type": "integer",
                                "description": "Seconds to wait before stopping it, at most 600. Leave out for 120."},
                },
                "required": ["command"],
            },
        },
    }


DEFAULT_TIMEOUT = 120  # seconds, when the model asks for none
MAX_TIMEOUT = 600  # seconds; a longer request is cut to this, since small models often send milliseconds
DEFAULT_MAX_BYTES = 10000  # about 2,500 tokens of output, a sixth of a 16,000-token window
GRACE = 1.0  # seconds to wait for the pipe to close once the shell has ended
CHUNK = 65536
# /bin/sh points stderr at stdout, then becomes the chosen shell, so both reach one pipe in the order written.
MERGE = 'exec "$0" -c "$1" 2>&1'
SIGNALS = ((1, "SIGHUP"), (2, "SIGINT"), (3, "SIGQUIT"), (6, "SIGABRT"), (9, "SIGKILL"),
           (11, "SIGSEGV"), (13, "SIGPIPE"), (14, "SIGALRM"), (15, "SIGTERM"))  # same numbers on Linux and macOS
TIMED_OUT = ("Timed out after {}, so the command and every process it started were stopped. If it needs more "
             "time, run it again with a larger timeout. Servers and watch modes never end, so do not run them here.")
LEFT_RUNNING = " Processes it left running in the background were stopped."
CUT = "\n[... {} bytes not shown. To see them, send the output to a file and search it ...]\n"


class ShellError(Exception):
    pass


def shell(command, cwd, timeout=DEFAULT_TIMEOUT, max_bytes=DEFAULT_MAX_BYTES, shell_path="bash"):
    # 1. Check the arguments. The model chose command and timeout, so the errors are written for it.
    if not isinstance(command, str) or not command.strip():
        raise ShellError("shell: the command is empty.")
    if type(timeout) is not int or timeout < 1:
        raise ShellError("shell: timeout must be a whole number of seconds, at least 1.")
    if type(max_bytes) is not int or max_bytes < 1:
        raise ShellError("shell: max_bytes must be at least 1.")
    if not os.path.isdir(cwd):
        raise ShellError("shell: the working directory " + str(cwd) + " does not exist.")
    timeout = min(timeout, MAX_TIMEOUT)

    # 2. Start the shell in a new process group, with empty input and stderr merged into stdout.
    proc = subprocess.Popen(["/bin/sh", "-c", MERGE, shell_path, command], cwd=cwd, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, process_group=0)
    kept = {"head": bytearray(), "tail": bytearray(), "total": 0, "lock": threading.Lock()}
    reader = threading.Thread(target=read_all, args=(proc.stdout, kept, max_bytes), daemon=True)
    reader.start()

    # 3. Wait until the timeout. Then stop the whole group, not only the shell.
    timed_out = left_running = False
    try:
        proc.wait(timeout)
    except subprocess.TimeoutExpired:
        timed_out = kill_group(proc.pid)
        proc.wait()

    # 4. Stop whatever the command left running in its group, such as `server &`.
    if not timed_out:
        left_running = kill_group(proc.pid)

    # 5. Wait briefly for the pipe to close. A process that left the group may hold it open.
    reader.join(GRACE)
    if not reader.is_alive():
        proc.stdout.close()

    # 6. Say how it ended, then the output with its middle cut out if it was too long.
    code = proc.returncode  # negative when a signal ended the shell
    status = ending(timed_out, timeout, -code if code < 0 else None, code) + (LEFT_RUNNING if left_running else "")
    with kept["lock"]:
        omitted = kept["total"] - len(kept["head"]) - len(kept["tail"])
        head, tail = bytes(kept["head"]), bytes(kept["tail"])
    text = head.decode("utf-8", "replace")
    if omitted > 0:
        text += CUT.format(omitted)
    text = (text + tail.decode("utf-8", "replace")).rstrip("\r\n")
    return status + ("\nOutput:\n" + text if text else "\nNo output.")


def read_all(pipe, kept, max_bytes):
    # Keep the first half of max_bytes and a rolling window of the last half, so memory stays bounded.
    head_cap = max_bytes // 2
    tail_cap = max_bytes - head_cap
    size = 1
    while size > 0:  # ends at end of file, which comes at the latest when the group is stopped
        chunk = os.read(pipe.fileno(), CHUNK)
        size = len(chunk)
        with kept["lock"]:
            room = head_cap - len(kept["head"])
            kept["head"] += chunk[:room]
            kept["tail"] += chunk[room:]
            del kept["tail"][:-tail_cap]
            kept["total"] += size


def kill_group(pid):
    # True if any process was still in the group. The group id is the shell's pid (process_group=0).
    try:
        os.killpg(pid, signal.SIGKILL)
        return True
    except (ProcessLookupError, PermissionError):
        return False


def signal_text(number):
    name = dict(SIGNALS).get(number)
    return "signal %d%s" % (number, " (" + name + ")" if name else "")


def ending(timed_out, seconds, signal_number, code):
    if timed_out:
        return TIMED_OUT.format("1 second" if seconds == 1 else "%d seconds" % seconds)
    if signal_number is not None:
        return "Killed by " + signal_text(signal_number) + "."
    if code == 126:
        return "Exit code 126, which usually means a file was not executable."
    if code == 127:
        return "Exit code 127, which usually means the command was not found."
    if 128 < code <= 192:
        return "Exit code %d, which usually means it was killed by %s." % (code, signal_text(code - 128))
    return "Exit code %d." % code
