# instruction_files - find the project instruction files an agent should load and merge them into one text.
#
#   found = instruction_files("/home/me/repo/api", "/home/me/repo")       # AGENTS.md from repo down to repo/api
#   found = instruction_files(cwd, root, names=("CLAUDE.md", "AGENTS.md"), user_files=("/home/me/.claude/CLAUDE.md",))
#   system_prompt += "\n\n" + found["text"]
#
# Returns {"text", "files": [{"path", "text"}], "skipped": [{"path", "reason"}]}: merged text and a report.
# Independent reference code. Not the source of any product.

import os

SPACE = " \t\r\n"  # what counts as whitespace, spelled out so all three languages strip the same characters


class InstructionFilesError(Exception):
    pass


def instruction_files(cwd, root, names=("AGENTS.md",), user_files=(), allow=(), max_bytes=16384, max_depth=4):
    # 1. Check the arguments, since each of these would silently load nothing.
    if not names or not all(names):
        raise InstructionFilesError("instruction_files: names must list at least one file name")
    if max_bytes < 1:
        raise InstructionFilesError("instruction_files: max_bytes must be 1 or more")
    if max_depth < 0:
        raise InstructionFilesError("instruction_files: max_depth must be 0 or more")
    for what, path in (("root", root), ("cwd", cwd)):
        if not os.path.isdir(path):
            raise InstructionFilesError("instruction_files: %s is not a folder: %s" % (what, path))
    real_root, real_cwd = os.path.realpath(root), os.path.realpath(cwd)
    if not inside(real_cwd, real_root):
        raise InstructionFilesError("instruction_files: cwd is not inside root")

    # 2. List the candidates: the user files first, then each folder from root down to cwd.
    folders = [real_root]
    rel = os.path.relpath(real_cwd, real_root)
    for part in [] if rel == "." else rel.split(os.sep):
        folders.append(os.path.join(folders[-1], part))
    groups = [list(user_files)] + [[os.path.join(folder, name) for name in names] for folder in folders]

    # 3. In each group the first usable file wins; any other file there is reported as shadowed.
    st = {"root": real_root, "allowed": [real_root] + [real_path(a) for a in allow], "left": max_bytes,
          "max_depth": max_depth, "seen": set(), "files": [], "skipped": []}
    for n, group in enumerate(groups):
        used = ""
        for path in group:
            if not os.path.exists(path):
                continue  # most folders have no instruction file
            if used and real_path(path) in st["seen"]:
                continue  # the same file through a link, such as CLAUDE.md linked to AGENTS.md
            if used:
                st["skipped"].append({"path": label(st, real_path(path)), "reason": "shadowed by " + used})
            elif load_tree(st, path, n == 0):
                used = label(st, real_path(path))
    text = "\n\n".join("Instructions from %s:\n\n%s" % (f["path"], f["text"]) for f in st["files"])
    return {"text": text, "files": st["files"], "skipped": st["skipped"]}


def load_tree(st, top, trusted):
    # 4. Load one file, then the files it includes, depth first. Returns whether the top file counts as used.
    queue, i = [(top, 0)], 0
    while i < len(queue):  # each include is a line of a loaded file, and loaded bytes are capped
        path, depth = queue[i]
        i += 1
        real = real_path(path)
        name = label(st, real)
        text, size, why = load_file(st, real, depth, trusted and depth == 0)
        if why:
            st["skipped"].append({"path": name, "reason": why})
            if depth == 0:
                return why == "already included"  # its text is in already, so the folder is covered
            continue
        st["seen"].add(real)
        st["files"].append({"path": name, "text": text.strip(SPACE)})
        st["left"] -= size
        if trusted and depth == 0:
            st["allowed"].append(os.path.dirname(real))  # the user's own file may include its neighbours
        # 5. Includes go straight after the file that names them, so the merged text keeps their order.
        folder = os.path.dirname(real)
        queue[i:i] = [(os.path.join(folder, p), depth + 1) for p in includes(text)]
    return True


def load_file(st, real, depth, trusted):
    # Returns (text, size in bytes, "") or (None, 0, the reason it was skipped).
    if not os.path.exists(real):
        return None, 0, "not found"
    if not trusted and not any(inside(real, folder) for folder in st["allowed"]):
        return None, 0, "outside the allowed folders"
    if real in st["seen"]:
        return None, 0, "already included"  # a cycle, or a file reached twice
    if depth > st["max_depth"]:
        return None, 0, "include depth over the limit"
    if not os.path.isfile(real):
        return None, 0, "not a file"
    size = os.path.getsize(real)
    if size > st["left"]:
        return None, 0, "over the size limit"  # checked before reading, so a huge file is never read
    try:
        with open(real, "rb") as f:
            data = f.read()
    except OSError:
        return None, 0, "cannot be read"
    try:
        text = data.decode("utf-8").removeprefix("\ufeff")  # some Windows editors start files with a BOM
    except UnicodeDecodeError:
        return None, 0, "not UTF-8 text"
    if not text.strip(SPACE):
        return None, 0, "empty"
    return text, len(data), ""


def includes(text):
    # Paths from lines that hold only @path, outside fenced code blocks.
    found, fenced = [], False
    for line in text.split("\n"):
        line = line.strip(SPACE)
        if line.startswith("```") or line.startswith("~~~"):
            fenced = not fenced
        elif not fenced and len(line) > 1 and line[0] == "@" and " " not in line and "\t" not in line:
            found.append(line[1:])
    return found


def real_path(path):
    # Links resolved for a file that exists; a missing one is only tidied, so it can still be named.
    return os.path.realpath(path) if os.path.exists(path) else os.path.normpath(path)


def label(st, real):
    return os.path.relpath(real, st["root"]) if inside(real, st["root"]) else real


def inside(path, folder):
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)
