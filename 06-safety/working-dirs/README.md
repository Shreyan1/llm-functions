# working-dirs

`working-dirs` keeps the short list of folders an agent may work in and checks every path a file tool wants against it, following links first.

Known as: `/add-dir`, `--add-dir` and `additionalDirectories` (Claude Code), `--add-dir` and writable roots (Codex CLI), `--include-directories` and `/directory add` (Gemini CLI), multi-root workspaces (Cline), working directories, workspace roots.

## What it does

An agent starts in one project folder, but work often spans two, such as an app and its shared library. `working-dirs` holds the list in a small state object and answers one question before each file tool runs, namely whether this path lies inside a working folder.

- **The list:** The project root comes first and stays. `add_dir` and `remove_dir` change the rest, as an `/add-dir` command would. `change_dir` moves the current folder, which must stay inside the list.
- **The check:** `check_path` returns the ==real path to hand the tool==, or a refusal whose reason names the allowed folders.
- **The hand-over:** `describe_dirs` gives the list for `sandbox`, the root for `permission-rules` and a paragraph for the system prompt.

```
state    {"dirs": ["/home/me/app", "/home/me/shared-lib"], "cwd": "/home/me/app", "home": "/home/me"}
check    "../shared-lib/util.py"   allowed, path /home/me/shared-lib/util.py
check    "out/keys.txt"            refused, out is a link to /home/me/secret
```

## The problem

Without a list, an agent either cannot reach the library or reaches everything. A careless check is worse, because it looks safe.

- **Text is not a location:** `src/../../.ssh/id_rsa` starts inside the project and ends outside, and so does `docs/notes` when `docs` is a link.
- **New files do not exist yet:** A check that follows links only on existing paths lets `link/new.txt` through, and the write lands wherever the link points.
- **Lists drift:** Adding `~` gives the agent every file you own, and a folder added twice makes the prompt longer for nothing.

## Flowchart

The whole of `check_path` at a glance. Every refusal is an answer with a reason for the model, never an exception.

```flowchart
start: CHECK_PATH(state, path)
if: Empty, NUL, too long or bad ~? | yes: end: Refused, with the reason
if: Starts with ~/? | yes: step: Put the home folder in place of ~
step: Join a relative path to the current folder
step: Remove . and .. from the text
step: Follow links in the longest part that exists
if: A broken link or a loop? | yes: end: Refused, with the reason
if: Inside a working folder? | yes: end: Allowed, with the real path
end: Refused, naming the working folders
```

## Algorithm

The same path in words. Steps 1 to 3 turn the model's text into a real path, which `add_dir`, `change_dir` and `remove_dir` also use, and steps 4 and 5 compare it with the list.

1. **Read the text:** Refuse an empty path, a NUL character or more than 4,096 characters. Expand a leading `~`, and refuse `~bob`, because only your own home is known. {lines 1-5}
2. **Join and tidy:** A relative path starts from the current folder. Then `.` and `..` are removed from the text, leaving one absolute path. {lines 6-10}
3. **Follow links:** Resolve the links in the longest part of the path that exists, and keep the rest, a file still to be created, as written. A broken link or a loop is refused, because where it leads is unknown. {lines 11-16}
4. **Compare:** The path is allowed if it equals a working folder or starts with one followed by `/`, so `/home/me/app2` is not inside `/home/me/app`. {lines 17-18}
5. **Refuse with a reason:** Otherwise say what the path resolved to and list the working folders, so the model can try again. {line 19}

## Pseudocode

The exact version. The rest of the page refers to the line numbers of the first block.

```pseudocode
CHECK_PATH(state, path)
 1  if path is empty, has a NUL or is over 4,096 characters then return refused
 2  if path = "~" or path starts with "~/" then
 3      if state.home is empty then return refused
 4      path ← state.home + path without its first character
 5  else if path starts with "~" then return refused     ▷ ~bob is not supported
 6  if path does not start with "/" then path ← state.cwd + "/" + path
 7  parts ← [ ]
 8  for each p in path split at "/" do
 9      if p = ".." then remove the last item of parts
10      else if p ≠ "" and p ≠ "." then append p to parts
11  real ← "/" + parts joined with "/"              ▷ when nothing below / exists
12  for i ← length(parts) down to 1 do
13      head ← "/" + parts[1..i] joined with "/"
14      if REALPATH(head) succeeds then
15          real ← REALPATH(head) + each of parts[i+1..] after a "/";  exit the loop
16      if head exists, so it is a broken link or a loop, then return refused
17  for each d in state.dirs do
18      if real = d or real starts with d + "/" then return allowed, real, d
19  return refused, real, OUTSIDE(path, real, state.dirs)
```

```pseudocode
ADD_DIR(state, path, allow_broad, max_dirs)
1  real, missing ← lines 1-16 of CHECK_PATH, raising an error where it refuses
2  if missing then error NOT_FOUND
3  if real is not a folder then error NOT_DIR
4  if not allow_broad and (real = "/" or state.home is inside real) then error BROAD
5  if some d in state.dirs holds real then return state, "already inside d"
6  dropped ← the added folders (not the root) inside real
7  kept ← state.dirs without dropped
8  if length(kept) ≥ max_dirs then error TOO_MANY
9  return state with dirs ← kept + [real], "Added real"
```

```pseudocode
CHANGE_DIR(state, path)
1  real ← lines 1-3 of ADD_DIR                       ▷ exists and is a folder
2  if no d in state.dirs holds real then error OUTSIDE
3  return state with cwd ← real
```

```pseudocode
REMOVE_DIR(state, path)
1  real ← lines 1-16 of CHECK_PATH
2  if real = state.dirs[1] then error REMOVE_ROOT
3  if real is not among the added folders then error NOT_ADDED, listing them
4  dirs ← state.dirs without real
5  if no d in dirs holds state.cwd then cwd ← dirs[1] else cwd ← state.cwd
6  return state with dirs and cwd
```

`START_DIRS(root, home)` checks the root as ADD_DIR lines 1-4 do and makes it the list and the current folder. `DESCRIBE_DIRS` returns the list as `writable`, its first entry as `root`, and the prompt paragraph.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Resolve `..` from the text, or by following links?** From the text, as `read-and-search` does. ==Hand the tool the returned path, never the model's text==, because `link/..` means something else to the operating system.
- **What about a path that does not exist yet?** Links are followed on the longest part that exists. Write tools ask about new files all the time, and a link to a folder outside must not let one through.
- **Why refuse `~` and its parents by default?** A folder that holds the home folder opens your keys and every other project. `allow_broad` is there for someone who means it.
- **What happens to duplicates and nested folders?** A folder already covered changes nothing, and a new folder that holds added ones replaces them. The root always stays first, because other tools anchor on it.
- **How many folders?** Eight by default, root included, through `max_dirs`. Each one lengthens the prompt, and Gemini CLI caps its list at five.
- **Can the current folder leave the list?** No. Removing the folder that holds it moves it back to the root, so relative paths never start outside.

## Use it

Make the state once, change it when the user types a command, and call `check_path` in every file tool. Pass `describe_dirs(state)["writable"]` to `sandbox_command` and its `root` to `check_permission`.

```python
import os
from working_dirs import start_dirs, add_dir, check_path, describe_dirs

state = start_dirs(os.getcwd(), home=os.path.expanduser("~"))
state = add_dir(state, "../shared-lib")["state"]           # the user typed /add-dir ../shared-lib
system = "You are a coding assistant. " + describe_dirs(state)["prompt"]

def read_file(path):                                        # the tool the model calls
    verdict = check_path(state, path)
    if not verdict["allowed"]:
        return verdict["reason"]                            # sent back to the model as the tool result
    return open(verdict["path"], encoding="utf-8").read()
```

## Code

The same functions in three languages, each complete on its own. Paths are POSIX paths, so Windows is not covered.

{{code}}

## On local models

Small models guess paths. These are the guesses the check was written around.

- **Invented absolute paths:** A small model may write `/home/user/project/src/main.py` for a project it has never seen. The refusal lists the real folders, so the next call can use one.
- **Climbing with `..`:** A path such as `../other/file` is refused until the user adds that folder, and the reason says outside, not missing.
- **Home paths:** `~/project/file` is expanded when a home folder was given, and refused with a clear reason when not.
- **Where relative paths start:** The prompt paragraph names the current folder.

## How it was tested

The scripted cases build a temporary folder tree with links to a folder outside, a file outside and a folder inside, a broken link and a link to itself, and run the same steps in all three languages.

{{verified}}

## In real tools

Five tools that let an agent work in more than one folder, as their public docs describe them. Nothing here is copied from them.

- **Claude Code:** Documented as adding folders with `--add-dir`, `/add-dir` or `additionalDirectories`, under the same permission rules as the launch folder. `/cd` moves the primary folder, and two settings make file tools refuse paths outside. [Working directories](https://code.claude.com/docs/en/permissions#working-directories)
- **Codex CLI:** `--add-dir` is documented to "grant additional directories write access alongside the main workspace", as `writable_roots` does in config. `/tmp` and `$TMPDIR` are writable roots unless excluded, and a workspace root's `.git` is kept read-only. [Command line](https://learn.chatgpt.com/docs/developer-commands?surface=cli), [Config reference](https://learn.chatgpt.com/docs/config-file/config-reference), [Permissions](https://learn.chatgpt.com/docs/permissions)
- **Gemini CLI:** `--include-directories` and `/directory add` are documented as adding workspace folders, absolute or relative to the current folder, five at most. [Commands](https://geminicli.com/docs/reference/commands), [Configuration](https://geminicli.com/docs/reference/configuration)
- **opencode:** A path outside the current location and its worktree is documented as checked against an `external_directory` permission, which allows by default. Such paths are canonicalised before matching. [Permissions](https://opencode.ai/docs/permissions/)
- **Cline:** In a multi-root workspace the first folder is documented as the primary one, which alone supplies rules, skills and Git features. Checkpoints are off. [Multi-root workspace](https://docs.cline.bot/features/multiroot-workspace)
