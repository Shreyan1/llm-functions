# sandbox

`sandbox` wraps a shell command in the operating system's own sandbox, so the command can write only to chosen folders and reach the network only when allowed.

Known as: sandboxing (Claude Code, Gemini CLI `--sandbox`), sandbox modes such as `workspace-write` (Codex CLI), Seatbelt and `sandbox-exec` (macOS), bubblewrap and `bwrap` (Linux).

## What it does

Permission rules read the text of a command and guess what it will do. A sandbox does not guess, because the kernel checks every file the command opens and every connection it makes. `sandbox` builds the command line that starts a command inside it.

- **In and out:** A command, a policy (writable folders, network on or off), the platform and the sandbox program go in. An argument list comes out, plus the profile text on macOS.
- **Nothing runs:** ==The same call gives the same list on any machine==, so the tests check it exactly.
- **Missing program:** `find_sandbox` looks for the sandbox program and says clearly when it is not there.

```
policy   {"writable": ["/home/me/project", "/tmp"], "network": false}
linux    bwrap --ro-bind / / --dev /dev --unshare-pid --proc /proc
               --bind /home/me/project /home/me/project --bind /tmp /tmp
               --unshare-net --die-with-parent --new-session -- /bin/bash -c "npm test"
```

## The problem

An agent that runs commands without asking each time needs a limit that does not depend on reading the command correctly.

- **Commands hide what they do:** `python3 build.py` may delete your home folder, and no rule that reads those words can know.
- **One approval covers too much:** Allowing `npm test` allows every script the tests run, including one a dependency added.

## Flowchart

The whole of `sandbox_command` at a glance. Every check comes first, so a bad policy never produces a looser sandbox.

```flowchart
start: SANDBOX_COMMAND(command, policy, platform, tool)
if: Bad platform, command or path? | yes: end: Error
if: Unknown policy key or wrong type? | yes: end: Error
if: Folder not plain, or a macOS link? | yes: end: Error naming the folder
if: Linux? | yes: end: Return the bwrap list
step: Start a profile that denies by default and reads anything
step: Allow writes under each folder, passed as a parameter
if: Network on? | yes: step: Add internet and DNS rules
end: Return sandbox-exec, the profile and the folders
```

## Algorithm

The same path in words. Steps 1 and 2 check the input, steps 3 to 5 build the command. Before any of it, `find_sandbox` (the second block below) finds the program.

1. **Check the arguments:** The platform, command, program and shell are checked. The policy may hold only `writable` and `network`, so a misspelt key is an error, not a missing rule. {lines 1-5}
2. **Check the folders:** Each must be absolute, written plainly and not `/`. On macOS, `/tmp`, `/var` and `/etc` are links into `/private` and the sandbox compares real paths, so they are refused with the path to use. {lines 6-8}
3. **Write the macOS profile:** Deny everything, then allow running programs, reading any file, writing to the null and terminal devices, writing under each folder, and the network if it is on. {lines 9-13}
4. **Build the macOS command:** The program, the profile, each folder as a `-D` parameter, then the shell and the command. {lines 14-15}
5. **Build the Linux command:** `bwrap` mounts the disk read-only, mounts each folder again as writable, and with the network off gives the command an empty network of its own. {lines 16-19}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
SANDBOX_COMMAND(command, policy, platform, tool, shell)
 1  if platform ∉ {macos, linux} then error
 2  if command is blank, or tool or shell is not an absolute path, then error
 3  if policy is not an object, or has a key but writable and network, then error
 4  writable ← policy.writable, or [ ];  network ← policy.network, or false
 5  if writable is not a list of at most 32, or network is not a boolean, then error
 6  for each p in writable do
 7      if p is not text, is "/", has a NUL, or has a "", "." or ".." part, error
 8      if platform = macos and p is under /tmp, /var or /etc then error  ▷ /private
 9  if platform = macos then
10      profile ← BASE                            ▷ deny by default, read anything
11      if writable is not empty then
12          profile ← profile + one rule allowing writes under each WRITABLE_i
13      if network then profile ← profile + NETWORK
14      argv ← [tool, -p, profile] + [-D, "WRITABLE_i=" + writable[i]] for each i
15      return (argv + [shell, -c, command], profile)
16  argv ← [tool, --ro-bind / /, --dev /dev, --unshare-pid, --proc /proc]
17  for each p in writable do argv ← argv + [--bind, p, p]
18  if not network then argv ← argv + [--unshare-net]
19  return (argv + [--die-with-parent, --new-session, --, shell, -c, command], "")
```

```pseudocode
FIND_SANDBOX(platform, search_path)
1  name ← sandbox-exec on macos, bwrap on linux, otherwise error
2  for each folder d in search_path, split at ":" do
3      if d starts with "/" and d/name is an executable file then return d/name
4  error NOT_FOUND                ▷ "ask the user before running it without one"
```

`BASE` imports Apple's `system.sb`, the rules that let a program start and use basic system services. `NETWORK` allows internet sockets, the DNS resolver and the services that check TLS certificates and proxy settings.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Build the command, or run it?** Build it. A pure function is tested exactly on any machine, and the caller runs the list with its own runner.
- **What if the sandbox program is missing?** `find_sandbox` raises an error that says so, and nothing runs. ==Falling back to an unsandboxed run must be the user's choice==, never a quiet default.
- **Deny by default, or only deny writes?** Deny by default on macOS. A profile that blocks only writes still lets a command ask a program outside the sandbox, such as Terminal through AppleScript, to act for it.
- **Why pass folders as parameters?** A folder name pasted into the profile could contain `")`, close the rule early and add its own. A `-D` parameter is a plain value.
- **Why use a deprecated program?** Apple's manual page marks `sandbox-exec` as deprecated in favour of the App Sandbox, which is for apps, not command lines. It still ships with macOS 27, and the tools below use it.
- **What does it not stop?** Reading your files, using all the CPU and memory, and on Linux connecting to a Unix socket on disk, such as Docker's. So it ==limits writes and the network, and is not full isolation==. For a model that may be hostile, use a container or a virtual machine. Read limits, a `.git` kept read-only, a host allowlist and Windows are left out, because each needs much more code.

## Use it

Find the program once, build the list for each command, and run it with your own runner, or pass `shlex.join(argv)` to `shell` from 05-tools. Pass real paths, which on macOS means `/private/tmp`, not `/tmp`.

```python
import os, subprocess
from sandbox import find_sandbox, sandbox_command, SandboxError

platform = "macos" if os.uname().sysname == "Darwin" else "linux"
root = os.path.realpath("/my/project")
try:
    tool = find_sandbox(platform, "/usr/bin" if platform == "macos" else os.environ["PATH"])
except SandboxError as e:
    raise SystemExit(str(e))           # stop, or ask the user whether to run unsandboxed
policy = {"writable": [root, os.path.realpath(os.environ.get("TMPDIR", "/tmp"))], "network": False}
argv = sandbox_command("npm test", policy, platform, tool)["argv"]
print(subprocess.run(argv, cwd=root, capture_output=True, text=True).stdout)
```

## Code

The same functions in three languages. Each file is complete on its own and builds the same list for the same input. The Rust file needs a Unix system.

{{code}}

## On local models

The sandbox holds whatever the model does, but small models react badly to its refusals. Tell the model in the tool description which folders it may write and whether the network is on.

- **Misreading a refusal:** "Operation not permitted" looks like a permission problem, so a small model may try `chmod` or `sudo`, which fail too.
- **No network:** `npm install` fails with a name lookup error, which a small model may report as an outage. Install dependencies first, or turn the network on with the user's agreement.
- **Policy values as text:** A policy built from model output may hold `"false"` for the network, which reads as true in most languages. It is refused (pseudocode line 5).

## How it was tested

The scripted cases need no sandbox, so they run the same on Linux and macOS. The macOS profile was also run by hand on macOS 27.2.1 (7 December 2026). Writes inside the project and temp folder worked and writes elsewhere failed, `git`, `cc`, `python3` and `node` ran, and `sudo` was refused. With the network off `curl` could not resolve a host, and with it on `curl` fetched a page while a Unix socket outside stayed closed. ==The Linux list was not run==, because no Linux machine was available, so it rests on the bubblewrap manual.

{{verified}}

## In real tools

Four tools that sandbox shell commands, as their public docs describe them. Nothing here is copied from them.

- **Claude Code:** Documented as using Seatbelt on macOS and bubblewrap on Linux, with writes limited to the working and temp folders and network through a proxy with a host allowlist. When the sandbox cannot start, commands run without it by default, and `failIfUnavailable` makes it exit instead. [Sandboxing](https://code.claude.com/docs/en/sandboxing)
- **sandbox-runtime (open source):** The package behind that sandbox, documented as using "dynamically generated Seatbelt profiles" on macOS and bwrap on Linux. [sandbox-runtime](https://github.com/anthropic-experimental/sandbox-runtime)
- **Codex CLI:** Documented as using `sandbox-exec` with a profile per mode on macOS and `bwrap` with seccomp on Linux, with the network off by default and `.git` read-only inside writable folders. Its Linux notes describe `--ro-bind / /` with writable folders bound on top. [Sandbox and approvals](https://developers.openai.com/codex/agent-approvals-security), [Linux sandbox](https://github.com/openai/codex/blob/main/codex-rs/linux-sandbox/README.md)
- **Gemini CLI:** Documented as using a Seatbelt profile on macOS, by default one that confines writes to the project folder and allows the network, or a container such as Docker. [Sandboxing](https://geminicli.com/docs/cli/sandbox/)
