# checkpoints - undo for an agent's file edits, one checkpoint per user prompt.
#
#   begin(".checkpoints", "p3", len(messages))                   # the user sent prompt 3
#   before_write(".checkpoints", "/work/app", "src/a.py")        # in the edit tool, before it writes
#   out = rewind(".checkpoints", "/work/app", "p3", messages)    # files and conversation as they were
#
# store: directory holding index.json and copies/. root: absolute project path; paths outside it are
# refused. Paths are POSIX, contents bytes. rewind returns {"restored", "deleted"} (+ "messages").
# Independent reference code. Not the source of any product.

import json
import os
import pathlib
import secrets


class CheckpointsError(Exception):
    pass


def begin(store, checkpoint_id, message_index, max_checkpoints=100):
    if max_checkpoints < 1:
        raise CheckpointsError("checkpoints: max_checkpoints must be at least 1")
    # 1. Open an empty checkpoint for this prompt.
    index = load_index(store)
    checkpoints = index["checkpoints"]
    if any(c["id"] == checkpoint_id for c in checkpoints):
        raise CheckpointsError("checkpoints: checkpoint already exists: " + checkpoint_id)
    checkpoints.append({"files": [], "id": checkpoint_id, "message_index": message_index})
    # 2. Drop the oldest checkpoints over the cap, with their copies; return their ids.
    excess = max(0, len(checkpoints) - max_checkpoints)
    dropped = checkpoints[:excess]
    index["checkpoints"] = checkpoints[excess:]
    delete_copies(store, dropped)
    save_index(store, index)
    return [c["id"] for c in dropped]


def before_write(store, root, path):
    # 1. Make the path relative to root; refuse anything outside it or through a link.
    rel = relative_path(root, path)
    check_links(root, rel, True)
    index = load_index(store)
    if not index["checkpoints"]:
        raise CheckpointsError("checkpoints: no checkpoint has been started")
    current = index["checkpoints"][-1]
    # 2. First touch wins: a later copy would hold the agent's own half-finished edit.
    if any(f["path"] == rel for f in current["files"]):
        return False
    # 3. Copy the file's bytes to copies/<n>, or record None if it does not exist.
    full = os.path.join(root, rel)
    saved = None
    if os.path.exists(full):
        if not os.path.isfile(full):
            raise CheckpointsError("checkpoints: not a file: " + rel)
        saved = str(index["next_copy"])
        index["next_copy"] += 1
        copy = os.path.join(store, "copies", saved)
        os.makedirs(os.path.dirname(copy), exist_ok=True)
        if os.path.lexists(copy):
            os.remove(copy)  # a leftover, or a planted link: removed, never written through
        write_new(copy, pathlib.Path(full).read_bytes())
    # 4. Write the index after the copy, so it never names a copy that is missing.
    current["files"].append({"path": rel, "saved": saved})
    save_index(store, index)
    return True


def rewind(store, root, checkpoint_id, messages=None):
    # 1. Find the checkpoint; it and every later one are undone.
    index = load_index(store)
    checkpoints = index["checkpoints"]
    position = next((i for i, c in enumerate(checkpoints) if c["id"] == checkpoint_id), None)
    if position is None:
        raise CheckpointsError("checkpoints: unknown checkpoint: " + checkpoint_id)
    undone = checkpoints[position:]

    # 2. Walk newest to oldest, so for each path the oldest saved state wins.
    wanted = {}
    for checkpoint in reversed(undone):
        for f in checkpoint["files"]:
            wanted[f["path"]] = f["saved"]

    # 3. In sorted order: write the copy back, or delete a file that did not exist then.
    #    Every path is checked first, so a linked folder refuses the rewind before anything changes,
    #    and again just before it is changed, in case a folder was swapped for a link meanwhile.
    for rel in wanted:
        check_links(root, rel, False)
    restored, deleted = [], []
    for rel in sorted(wanted):
        full = os.path.join(root, rel)
        check_links(root, rel, False)
        if wanted[rel] is None:
            if os.path.lexists(full):
                os.remove(full)
                deleted.append(rel)
            continue
        data = pathlib.Path(store, "copies", wanted[rel]).read_bytes()
        if os.path.islink(full) or os.path.isfile(full):
            os.remove(full)  # a new file: never write through a link or into a hard-linked file
        os.makedirs(os.path.dirname(full), exist_ok=True)
        check_links(root, rel, False)
        write_new(full, data)
        restored.append(rel)

    # 4. Discard the undone checkpoints: they describe a timeline that no longer exists.
    delete_copies(store, undone)
    index["checkpoints"] = checkpoints[:position]
    save_index(store, index)

    # 5. Cut the conversation to just before that prompt, if messages were given.
    result = {"restored": restored, "deleted": deleted}
    if messages is not None:
        result["messages"] = list(messages[: undone[0]["message_index"]])
    return result


def list_checkpoints(store):
    # Oldest first, each with the sorted paths it saved.
    return [
        {"id": c["id"], "message_index": c["message_index"], "files": sorted(f["path"] for f in c["files"])}
        for c in load_index(store)["checkpoints"]
    ]


def relative_path(root, path):
    # Worked out on the text; check_links then looks at the disk.
    if not root.startswith("/"):
        raise CheckpointsError("checkpoints: root must be an absolute path: " + root)
    root_parts = normalise(root)
    parts = normalise(path if path.startswith("/") else root + "/" + path)
    if len(parts) <= len(root_parts) or parts[: len(root_parts)] != root_parts:
        raise CheckpointsError("checkpoints: path is outside the root: " + path)
    return "/".join(parts[len(root_parts):])


def check_links(root, rel, last):
    # Refuse a symbolic link in a folder of the path (or the file itself, if last): it could lead outside root.
    parts = rel.split("/")
    for i in range(1, len(parts) + (1 if last else 0)):
        prefix = "/".join(parts[:i])
        if os.path.islink(os.path.join(root, prefix)):
            raise CheckpointsError("checkpoints: path goes through a symbolic link: " + prefix)


def normalise(path):
    # Split an absolute path into parts, dropping "" and "." and applying "..".
    parts = []
    for part in path.split("/"):
        if part == "..":
            del parts[-1:]
        elif part not in ("", "."):
            parts.append(part)
    return parts


def load_index(store):
    path = os.path.join(store, "index.json")
    if not os.path.exists(path):
        return {"checkpoints": [], "next_copy": 1}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_index(store, index):
    # Keys are alphabetical everywhere, so the file is byte-identical whichever language wrote it.
    os.makedirs(store, exist_ok=True)
    # Written to a temporary file with a random name and renamed, so a crash mid-write cannot corrupt the index.
    path = os.path.join(store, "index.json")
    temp = "%s.%s.tmp" % (path, secrets.token_hex(8))
    write_new(temp, (json.dumps(index, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    os.replace(temp, path)


def write_new(path, data):
    # Create the file only if nothing has that name, not even a link (O_EXCL), so a write never follows a link.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
    with os.fdopen(fd, "wb") as f:
        f.write(data)


def delete_copies(store, checkpoints):
    for checkpoint in checkpoints:
        for f in checkpoint["files"]:
            if f["saved"] is not None:
                pathlib.Path(store, "copies", f["saved"]).unlink(missing_ok=True)
