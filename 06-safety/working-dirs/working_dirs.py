# working_dirs - keep the folders an agent may work in, and check each path a file tool wants against them.
#
#   state = start_dirs("/home/me/app", home="/home/me")       # the project root; home is for ~ and the broad check
#   state = add_dir(state, "../shared-lib")["state"]            # /add-dir; change_dir and remove_dir work the same
#   verdict = check_path(state, "src/main.py")                  # before any file tool runs
#   text = open(verdict["path"]).read() if verdict["allowed"] else verdict["reason"]
#
# state is {"dirs": [root, added...], "cwd": str, "home": str}. Raises WorkingDirsError; check_path does not.
# Independent reference code. Not the source of any product.

import json
import os

MAX_PATH_CHARS = 4096  # a path is model text, so it is capped
MAX_QUOTE_CHARS = 200  # model text quoted back in a message is cut to this
ERRORS = {  # rule: allow R6 because this table is only read. Every error text; each {} is filled in order
    "root": "the project root must be an absolute path.",
    "home": "home must be an absolute path, or empty when there is none.",
    "state": "state must be the object that start_dirs returned.",
    "max_dirs": "max_dirs must be 1 or more.",
    "empty": "the path is empty.",
    "text": "the path has a NUL character or is longer than {} characters.",
    "no_home": "{} starts with ~, but no home folder was given.",
    "tilde_user": "{} starts with ~ but not ~/, and only your own home folder can be written as ~.",
    "unresolved": "{} cannot be resolved, because {} is a broken link, a link loop or a folder that cannot be read.",
    "not_found": "{} does not exist.",
    "not_dir": "{} is a file, not a folder.",
    "broad": "{} is the whole disk or holds the home folder, so it would open almost every file to the agent. "
             "Add a narrower folder, or pass allow_broad to add it anyway.",
    "too_many": "there are already {} working folders, the most allowed. Remove one first.",
    "remove_root": "{} is the project root, which cannot be removed.",
    "not_added": "{} is not an added working folder. {}",
    "outside": "{} is outside the working folders, because it resolves to {}. The working folders are {}.",
}


class WorkingDirsError(Exception):
    pass


def start_dirs(root, home="", allow_broad=False):
    # 1. Resolve the project root and the home folder once. The root is always the first folder.
    if not isinstance(root, str) or not root.startswith("/"):
        raise fail("root")
    if not isinstance(home, str) or home and not home.startswith("/"):
        raise fail("home")
    real_home = resolve("/", "", home)[0] if home else ""
    real = folder({"cwd": "/", "home": real_home}, root, allow_broad)
    return {"dirs": [real], "cwd": real, "home": real_home}


def add_dir(state, path, allow_broad=False, max_dirs=8):
    # 4. Add a folder: nothing changes if a folder already holds it; added folders inside it are dropped.
    check_state(state)
    if max_dirs < 1:
        raise fail("max_dirs")
    real = folder(state, path, allow_broad)
    dirs = state["dirs"]
    holder = holder_of(dirs, real)
    if holder:
        where = "a working folder" if holder == real else "inside the working folder " + holder
        note = real + " is already " + where + ", so nothing changed."
        return {"state": dict(state, dirs=list(dirs)), "note": note}
    dropped = [d for d in dirs[1:] if inside(d, real)]
    kept = [d for d in dirs if d not in dropped]
    if len(kept) >= max_dirs:
        raise fail("too_many", len(kept))
    note = "Added " + real + "." + (" It holds " + ", ".join(dropped) + ", so they were taken off the list."
                                    if dropped else "")
    return {"state": dict(state, dirs=kept + [real]), "note": note}


def remove_dir(state, path):
    # 5. Remove an added folder. If the current folder was inside it, go back to the project root.
    check_state(state)
    real = resolve(state["cwd"], state["home"], path)[0]
    dirs = state["dirs"]
    if real == dirs[0]:
        raise fail("remove_root", quote(path))
    if real not in dirs[1:]:
        added = "The added folders are " + ", ".join(dirs[1:]) + "." if len(dirs) > 1 else "No folders were added."
        raise fail("not_added", quote(path), added)
    kept = [d for d in dirs if d != real]
    cwd, note = state["cwd"], "Removed " + real + "."
    if not holder_of(kept, cwd):
        cwd = kept[0]
        note += " The current folder was inside it, so it is now the project root " + cwd + "."
    return {"state": dict(state, dirs=kept, cwd=cwd), "note": note}


def change_dir(state, path):
    # 6. Move the current folder. It must be a folder inside one of the working folders.
    check_state(state)
    real = folder(state, path, True)
    if not holder_of(state["dirs"], real):
        raise fail("outside", quote(path), real, ", ".join(state["dirs"]))
    return {"state": dict(state, dirs=list(state["dirs"]), cwd=real), "note": "The current folder is now " + real + "."}


def check_path(state, path):
    # 7. The check before a file tool runs. A refusal is an answer with a reason for the model, not an error.
    check_state(state)
    try:
        real = resolve(state["cwd"], state["home"], path)[0]
    except WorkingDirsError as e:
        return {"allowed": False, "path": "", "folder": "", "reason": str(e)}
    holder = holder_of(state["dirs"], real)
    if holder:
        return {"allowed": True, "path": real, "folder": holder, "reason": ""}
    reason = str(fail("outside", quote(path), real, ", ".join(state["dirs"])))
    return {"allowed": False, "path": real, "folder": "", "reason": reason}


def describe_dirs(state):
    # 8. The list in the shapes other functions take, and one paragraph for the system prompt.
    check_state(state)
    dirs = state["dirs"]
    names = dirs[0] + " (the project root)" + "".join(", " + d for d in dirs[1:-1])
    names += " and " + dirs[-1] if len(dirs) > 1 else ""
    prompt = ("You may read and change files only inside these working folders, " + names + ". Relative paths "
              "start from the current folder, " + state["cwd"] + ". A path outside these folders is refused, so "
              "if the task needs one, ask the user to add it.")
    return {"root": dirs[0], "writable": list(dirs), "cwd": state["cwd"], "prompt": prompt}


def resolve(cwd, home, path):
    # 2. Expand ~, join a relative path to cwd and remove . and .. from the text. Then follow links in the
    #    longest part that exists and keep the rest as written: a file about to be created does not exist yet.
    #    Returns (the real path, whether part of it is missing).
    if not path:
        raise fail("empty")
    if "\0" in path or len(path) > MAX_PATH_CHARS:
        raise fail("text", MAX_PATH_CHARS)
    text = path
    if path == "~" or path.startswith("~/"):
        if not home:
            raise fail("no_home", quote(path))
        text = home + path[1:]
    elif path.startswith("~"):
        raise fail("tilde_user", quote(path))
    parts = []
    for part in (text if text.startswith("/") else cwd + "/" + text).split("/"):
        if part == "..":
            parts = parts[:-1]
        elif part not in ("", "."):
            parts.append(part)
    for i in range(len(parts), 0, -1):
        head = "/" + "/".join(parts[:i])
        try:
            real = os.path.realpath(head, strict=True)
        except OSError:
            if os.path.lexists(head):  # it is there but cannot be followed, so where it leads is unknown
                raise fail("unresolved", quote(path), head) from None
            continue
        return (real.rstrip("/") + "".join("/" + part for part in parts[i:])) or "/", i < len(parts)
    return "/" + "/".join(parts), bool(parts)


def folder(state, path, allow_broad):
    # 3. A folder to work in: it exists, it is a folder, and it is not / or a folder that holds home.
    real, missing = resolve(state["cwd"], state["home"], path)
    if missing:
        raise fail("not_found", quote(path))
    if not os.path.isdir(real):
        raise fail("not_dir", quote(path))
    if not allow_broad and (real == "/" or state["home"] and inside(state["home"], real)):
        raise fail("broad", real)
    return real


def check_state(state):
    dirs = state.get("dirs") if isinstance(state, dict) else None
    if not (isinstance(dirs, list) and dirs and all(isinstance(d, str) and d.startswith("/") for d in dirs)
            and isinstance(state.get("cwd"), str) and state["cwd"].startswith("/")
            and isinstance(state.get("home"), str)):
        raise fail("state")


def holder_of(dirs, real):
    # The first folder that holds real, or "".
    return next((d for d in dirs if inside(real, d)), "")


def inside(path, folder):
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def quote(text):
    # Model text as a JSON string, cut short so a message cannot flood the context.
    return json.dumps(text if len(text) <= MAX_QUOTE_CHARS else text[:MAX_QUOTE_CHARS] + "...", ensure_ascii=False)


def fail(key, *values):
    parts = ERRORS[key].split("{}")  # filled in order; not format(), so braces in paths stay as they are
    filled = "".join(str(value) + part for value, part in zip(values, parts[1:], strict=True))
    return WorkingDirsError("working_dirs: " + parts[0] + filled)
