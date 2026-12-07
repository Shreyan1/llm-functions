# session_diff - every file the agent changed this session, as one unified diff per file.
#
#   out = session_diff("/work/app", {"src/a.py": "/store/copies/1", "notes.md": None})
#   print(out["summary"])                                   # a line per file, then the total
#   patch = "".join(f["diff"] for f in out["files"])        # one patch for the whole session
#
# saved: path relative to root -> file holding its bytes before the agent first changed it, or None
# if it did not exist then. Returns {"files", "added", "removed", "summary"}; unchanged files are left out.
# Independent reference code. Not the source of any product.

import os
import pathlib

CONTEXT = 3  # unchanged lines shown around each change, as in diff -u and git diff
BINARY = "binary or not UTF-8, not diffed"
ENDINGS = "only line endings changed"
NO_NEWLINE = "\\ No newline at end of file\n"


class SessionDiffError(Exception):
    pass


def session_diff(root, saved, max_bytes=1_000_000, max_changes=1_000):
    if max_bytes < 1:
        raise SessionDiffError("session_diff: max_bytes must be at least 1")
    if max_changes < 1:
        raise SessionDiffError("session_diff: max_changes must be at least 1")
    files, added, removed = [], 0, 0
    # 1. Take the paths in sorted order (code point order, the same in all three languages).
    for path in sorted(saved):
        # 2. Read the saved copy and the file as it is now. Skip it if nothing differs.
        before = None
        if saved[path] is not None:
            if not os.path.isfile(saved[path]):
                raise SessionDiffError("session_diff: saved copy not found: " + saved[path])
            before = pathlib.Path(saved[path]).read_bytes()
        full = root + "/" + path
        after = pathlib.Path(full).read_bytes() if os.path.isfile(full) else None
        if before == after:
            continue
        entry = diff_file(path, before, after, max_bytes, max_changes)
        files.append(entry)
        added += entry["added"]
        removed += entry["removed"]
    # 7. One summary line per file, then the total.
    lines = []
    for f in files:
        counts = " (" + f["note"] + ")" if f["note"] else " +%d -%d" % (f["added"], f["removed"])
        lines.append(f["status"] + " " + f["path"] + counts)
    total = "%d file%s changed, +%d -%d" % (len(files), "" if len(files) == 1 else "s", added, removed)
    lines.append(total if files else "no files changed")
    return {"files": files, "added": added, "removed": removed, "summary": "\n".join(lines)}


def diff_file(path, before, after, max_bytes, max_changes):
    # 3. The status follows from which side is missing.
    status = "added" if before is None else "deleted" if after is None else "changed"
    entry = {"path": path, "status": status, "added": 0, "removed": 0, "note": "", "diff": ""}
    old, new = before or b"", after or b""
    # 4. Report, but do not diff, content that is too big, binary, or differs only in line endings.
    if max(len(old), len(new)) > max_bytes:
        entry["note"] = "too large to diff, over %d bytes" % max_bytes
        return entry
    old_text, new_text = decode(old), decode(new)
    if old_text is None or new_text is None:
        entry["note"] = BINARY
        return entry
    if status == "changed" and old_text.replace("\r\n", "\n") == new_text.replace("\r\n", "\n"):
        entry["note"] = ENDINGS
        return entry
    # 5. Find the shortest edit script, giving up beyond max_changes lines added plus removed.
    script = edit_script(split_lines(old_text), split_lines(new_text), max_changes)
    if script is None:
        entry["note"] = "too large to diff, over %d lines changed" % max_changes
        return entry
    entry["added"] = sum(1 for tag, _ in script if tag == "+")
    entry["removed"] = sum(1 for tag, _ in script if tag == "-")
    # 6. Write the headers and the hunks. An empty file added or emptied has no hunks.
    head = "--- /dev/null\n" if before is None else "--- a/" + path + "\n"
    head += "+++ /dev/null\n" if after is None else "+++ b/" + path + "\n"
    hunks = render_hunks(script)
    entry["diff"] = head + hunks if hunks else ""
    return entry


def decode(data):
    # A NUL byte or invalid UTF-8 means binary: a line diff of it would be noise.
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def split_lines(text):
    # Each line keeps its "\n", so "\r\n" stays in the text and a missing last newline shows.
    parts = text.split("\n")
    return [p + "\n" for p in parts[:-1]] + ([parts[-1]] if parts[-1] else [])


def edit_script(a, b, max_changes):
    # Myers' greedy algorithm: v[k] is the furthest x reached on diagonal k = x - y after d edits.
    if not a or not b:
        return [("-", line) for line in a] + [("+", line) for line in b]
    n, m = len(a), len(b)
    limit = min(n + m, max_changes)
    off = limit + 1
    v = [0] * (2 * limit + 3)
    trace = []
    for d in range(limit + 1):
        trace.append(list(v))
        for k in range(-d, d + 1, 2):
            down = k == -d or (k != d and v[off + k - 1] < v[off + k + 1])
            x = v[off + k + 1] if down else v[off + k - 1] + 1
            y = x - k
            while x < n and y < m and a[x] == b[y]:
                x, y = x + 1, y + 1
            v[off + k] = x
            if x >= n and y >= m:
                return backtrack(a, b, trace, off)
    return None


def backtrack(a, b, trace, off):
    # Walk the saved rounds from the end back to the start, one edit per round.
    script = []
    x, y = len(a), len(b)
    for d in range(len(trace) - 1, 0, -1):
        v, k = trace[d], x - y
        down = k == -d or (k != d and v[off + k - 1] < v[off + k + 1])
        px = v[off + k + 1] if down else v[off + k - 1]
        py = px - (k + 1 if down else k - 1)
        while x > px and y > py:
            x, y = x - 1, y - 1
            script.append((" ", a[x]))
        if down:
            y -= 1
            script.append(("+", b[y]))
        else:
            x -= 1
            script.append(("-", a[x]))
    script += [(" ", a[i]) for i in range(x - 1, -1, -1)]
    # Within each run of changes put the removed lines first, as diff -u and git do.
    ordered, held = [], []
    for tag, line in reversed(script):
        if tag == "+":
            held.append((tag, line))
        elif tag == "-":
            ordered.append((tag, line))
        else:
            ordered += held + [(tag, line)]
            held = []
    return ordered + held


def render_hunks(script):
    # Group the changes with CONTEXT lines around each; groups that overlap or touch become one hunk.
    spans = []
    for i, (tag, _) in enumerate(script):
        if tag == " ":
            continue
        if spans and i - CONTEXT <= spans[-1][1]:
            spans[-1][1] = min(len(script), i + CONTEXT + 1)
        else:
            spans.append([max(0, i - CONTEXT), min(len(script), i + CONTEXT + 1)])
    old_at, new_at = [0], [0]  # old and new line counts before each script entry
    for tag, _ in script:
        old_at.append(old_at[-1] + (tag != "+"))
        new_at.append(new_at[-1] + (tag != "-"))
    out = []
    for start, end in spans:
        out.append("@@ -%s +%s @@\n" % (span(old_at[start], old_at[end]), span(new_at[start], new_at[end])))
        for tag, line in script[start:end]:
            out.append(tag + line if line.endswith("\n") else tag + line + "\n" + NO_NEWLINE)
    return "".join(out)


def span(start, end):
    # GNU style: "5" for one line, "5,3" for three, and "4,0" (the line before) for none.
    if end - start == 1:
        return str(start + 1)
    return "%d,%d" % (start + 1 if end > start else start, end - start)
