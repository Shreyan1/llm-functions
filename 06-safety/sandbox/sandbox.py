# sandbox - wrap a shell command so the operating system limits where it may write and whether it may use the network.
#
#   tool = find_sandbox("macos", "/usr/bin")              # or ("linux", os.environ["PATH"]); raises if missing
#   policy = {"writable": ["/home/me/project", "/tmp"], "network": False}
#   wrapped = sandbox_command("npm test", policy, "linux", tool)   # -> {"argv": [...], "profile": ""}
#
# Builds the argument list only: sandbox-exec with a generated profile on macOS, bwrap on Linux. Raises SandboxError.
# Independent reference code. Not the source of any product.

import os

PLATFORMS = ("macos", "linux")
TOOLS = (("macos", "sandbox-exec", "macOS keeps it in /usr/bin."),
         ("linux", "bwrap", "Install the bubblewrap package."))
POLICY_KEYS = ("writable", "network")
MAX_WRITABLE = 32
# On macOS these are symbolic links into /private, and the sandbox matches the real path, so /tmp would never match.
MACOS_LINKS = ("/tmp", "/var", "/etc")
# Deny everything, then allow what a command line needs: Apple's base rules, running programs, reading any file,
# and writing to the null and terminal devices. Writable folders and network rules are added after this.
BASE_PROFILE = """(version 1)
(deny default)
(import "system.sb")
(allow process-exec process-fork)
(allow signal process-info* (target same-sandbox))
(allow file-read*)
(allow file-write* (literal "/dev/null") (literal "/dev/zero") (regex #"^/dev/tty") (subpath "/dev/fd"))
"""
# Internet sockets, the DNS resolver's socket, and the two services that check TLS certificates and proxy settings.
# Other Unix sockets (such as Docker's) stay closed.
NETWORK_PROFILE = """(allow system-socket)
(allow network-outbound (remote ip) (literal "/private/var/run/mDNSResponder"))
(allow network-inbound network-bind (local ip))
(allow mach-lookup (global-name "com.apple.TrustEvaluationAgent") (global-name "com.apple.SystemConfiguration.configd"))
"""
NOT_FOUND = "sandbox: {} was not found in the search path, so the command cannot run in a sandbox. {} " \
            "Ask the user before running it without one."


class SandboxError(Exception):
    pass


def sandbox_command(command, policy, platform, tool, shell="/bin/bash"):
    # 1. Check the arguments, so a typo can never quietly mean a looser sandbox.
    if platform not in PLATFORMS:
        raise SandboxError("sandbox: the platform must be macos or linux.")
    if not isinstance(command, str) or not command.strip():
        raise SandboxError("sandbox: the command is empty.")
    for name, path in (("tool", tool), ("shell", shell)):
        if not isinstance(path, str) or not path.startswith("/"):
            raise SandboxError("sandbox: the " + name + " must be an absolute path.")
    if not isinstance(policy, dict):
        raise SandboxError("sandbox: the policy must be an object with writable and network.")
    for key in policy:
        if key not in POLICY_KEYS:
            raise SandboxError("sandbox: unknown policy key " + str(key) + "; the keys are writable and network.")
    writable = policy.get("writable", [])
    network = policy.get("network", False)
    if not isinstance(writable, list) or len(writable) > MAX_WRITABLE:
        raise SandboxError("sandbox: policy.writable must be a list of at most %d folders." % MAX_WRITABLE)
    if not isinstance(network, bool):
        raise SandboxError("sandbox: policy.network must be true or false.")

    # 2. Check each writable folder: absolute, written plainly, never the whole disk.
    for path in writable:
        check_folder(path, platform)

    # 3. macOS: a profile that denies by default, with each folder passed as a parameter, never pasted in.
    if platform == "macos":
        profile = BASE_PROFILE
        if writable:
            rules = " ".join('(subpath (param "WRITABLE_%d"))' % i for i in range(len(writable)))
            profile += "(allow file-write* " + rules + ")\n"
        if network:
            profile += NETWORK_PROFILE
        argv = [tool, "-p", profile]
        for i, path in enumerate(writable):
            argv += ["-D", "WRITABLE_%d=%s" % (i, path)]
        return {"argv": argv + [shell, "-c", command], "profile": profile}

    # 4. Linux: the whole disk read-only, then each writable folder mounted again on top, writable.
    argv = [tool, "--ro-bind", "/", "/", "--dev", "/dev", "--unshare-pid", "--proc", "/proc"]
    for path in writable:
        argv += ["--bind", path, path]
    if not network:
        argv.append("--unshare-net")
    return {"argv": argv + ["--die-with-parent", "--new-session", "--", shell, "-c", command], "profile": ""}


def check_folder(path, platform):
    if not isinstance(path, str):
        raise SandboxError("sandbox: each writable folder must be a string.")
    if path == "/":
        raise SandboxError("sandbox: the whole file system (/) cannot be writable.")
    if "\0" in path:
        raise SandboxError("sandbox: a writable folder contains a NUL character.")
    parts = path.split("/")
    if not path.startswith("/") or any(part in ("", ".", "..") for part in parts[1:]):
        raise SandboxError("sandbox: writable folder " + path +
                           " must be an absolute path with no . or .. parts and no trailing slash.")
    for link in MACOS_LINKS:
        if platform == "macos" and (path == link or path.startswith(link + "/")):
            raise SandboxError("sandbox: on macOS " + link + " is a link to /private" + link +
                               ", so write /private" + path + " instead.")


def find_sandbox(platform, search_path):
    # 5. Look for the tool in each absolute folder of the search path. A relative entry such as "." is skipped,
    #    because a program in the project folder could pose as the sandbox.
    rows = [row for row in TOOLS if row[0] == platform]
    if not rows:
        raise SandboxError("sandbox: the platform must be macos or linux.")
    _, name, hint = rows[0]
    for folder in search_path.split(":"):
        path = folder.rstrip("/") + "/" + name
        if folder.startswith("/") and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    raise SandboxError(NOT_FOUND.format(name, hint))
