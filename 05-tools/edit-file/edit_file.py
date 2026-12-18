# edit_file - change a file by replacing one exact piece of its text: a tool definition and its handler.
#
#   reply = llm(messages, [edit_file_tool()])              # the definition the model reads
#   edit_file("app.py", "PORT = 8080", "PORT = 9090")      # -> "Replaced 1 occurrence in app.py."
#   edit_file("notes.md", "", "# Notes\n")                 # empty old text: create a new file
#
# Returns a short text for the model. Raises EditFileError, whose text is for the model too. No model calls.
# Independent reference code. Not the source of any product.

import json
import os
import re
import secrets


def edit_file_tool():
    return {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": (
                "Change a file by replacing one exact piece of its text with new text. "
                "Copy old_text from the file exactly, with the same spaces, tabs and line breaks, "
                "and without line numbers. "
                "old_text must appear exactly once in the file: if it appears more than once, "
                "add more of the surrounding lines, or set replace_all to true to change every copy. "
                "Keep old_text short: the lines you change plus a line or two around them. "
                "To create a new file, leave old_text empty and put the whole file in new_text."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string",
                             "description": "Path of the file, relative to the project directory."},
                    "old_text": {"type": "string", "description": "The exact text to replace, copied from the file."},
                    "new_text": {"type": "string", "description": "The text to put in its place."},
                    "replace_all": {"type": "boolean", "description": "Replace every copy of old_text. Default false."},
                },
                "required": ["path", "old_text", "new_text"],
            },
        },
    }


SPACE = " \t\r\n"  # what counts as whitespace, spelled out so all three languages agree
MAX_LINE_CHARS = 200  # quoted lines are cut, so a minified file cannot flood the context
LINE_NUMBER = re.compile(r"^ *[0-9]+ *(\t|[|:→] ?)")  # "  12\t", "12: ", "12| " from a numbered listing
ERRORS = {  # rule: allow R6 because this table is only read. Every error text; each {} is filled in order
    "same": "old_text and new_text are the same, so there is nothing to change.",
    "outside": "{} is outside the project directory; only files inside it can be edited.",
    "missing": "{} does not exist. Check the path, or leave old_text empty to create a new file.",
    "no_dir": "cannot create {} because its directory does not exist.",
    "is_dir": "{} is a directory, not a file.",
    "exists": "{} already exists, so old_text cannot be empty. Put the exact text you want to replace in old_text.",
    "not_utf8": "{} is not valid UTF-8 text, so it cannot be edited with this tool.",
    "many": "old_text appears {} times in {}. Include more of the surrounding lines in old_text so that it matches "
            "only one place, or set replace_all to true to change all {}.",
    "loose": "old_text was not found exactly in {}, and if trailing whitespace is ignored it matches {} places. "
             "Copy old_text exactly and include more of the surrounding lines.",
    "already": "old_text was not found in {}, but the file already contains new_text, so the edit seems to have "
               "been made already. Read the file before trying again.",
    "numbers": "old_text was not found in {}. Its lines start with line numbers, which are shown when a file is "
               "read but are not part of the file. Remove them from old_text and new_text.",
    "indent": "old_text was not found in {}. It matches the file from line {} if indentation is ignored, but line {} "
              "of the file is {} where old_text has {}. Copy tabs and spaces exactly.",
    "near": "old_text was not found in {}. Line {} of the file contains its first line: {}. "
            "Read the file again and copy old_text exactly, including spaces and line breaks.",
    "not_found": "old_text was not found in {}. "
                 "Read the file again and copy old_text exactly, including spaces and line breaks.",
}


class EditFileError(Exception):
    pass


def edit_file(path, old, new, replace_all=False, root="."):
    # 1. Refuse an edit that changes nothing.
    if old == new:
        raise fail("same")

    # 2. Resolve the path, following links, and refuse anything outside root.
    target = resolve_inside(root, path)

    # 3. A missing file is created when old is empty; an existing file is never overwritten.
    if not os.path.exists(target):
        if old:
            raise fail("missing", path)
        if not os.path.isdir(os.path.dirname(target)):
            raise fail("no_dir", path)
        save(target, "", new, "\n")
        return "Created " + path + "."
    if os.path.isdir(target):
        raise fail("is_dir", path)
    if not old:
        raise fail("exists", path)

    # 4. Read the file as UTF-8 and give the model's text the file's line endings.
    try:
        with open(target, "rb") as f:
            text = f.read().decode("utf-8")
    except UnicodeDecodeError:
        raise fail("not_utf8", path) from None
    eol = "\r\n" if "\r\n" in text else "\n"
    old = old.replace("\r\n", "\n").replace("\n", eol)
    new = new.replace("\r\n", "\n").replace("\n", eol)
    if old == new:
        raise fail("same")

    # 5. Exact match: exactly once, or every copy with replace_all.
    count = text.count(old)
    if count > 1 and not replace_all:
        raise fail("many", count, path, count)
    if count:
        save(target, text, text.replace(old, new), eol)  # every copy, which is the only one when count is 1
        return "Replaced %d occurrences in %s." % (count, path) if count > 1 else "Replaced 1 occurrence in %s." % path

    # 6. Compare whole lines with trailing whitespace ignored. Applied only when exactly one place matches.
    lines = text.split("\n")
    wanted = old.replace("\r\n", "\n")
    whole = wanted.endswith("\n")  # old ends with a line break, so the match takes the file's one too
    wanted = (wanted[:-1] if whole else wanted).split("\n")
    found = find_lines(lines, wanted, rstrip)
    if len(found) > 1:
        raise fail("loose", path, len(found))
    if found:
        i, j = found[0], found[0] + len(wanted)
        start = sum(len(line) + 1 for line in lines[:i])
        end = start + sum(len(line) + 1 for line in lines[i:j])  # just past the last matched line
        if not whole or j == len(lines):
            end -= 2 if lines[j - 1].endswith("\r") else 1  # stop before its line ending
        save(target, text, text[:start] + new + text[end:], eol)
        return "Replaced 1 occurrence in " + path + " (matched after ignoring trailing whitespace)."

    # 7. Explain the miss. Never repaired: a wrong guess would write garbage into the file.
    raise explain_miss(text, lines, wanted, new, path)


def resolve_inside(root, path):
    real_root = os.path.realpath(root)
    target = os.path.normpath(os.path.join(real_root, path))
    for _ in range(40):  # follow links even to a missing file, so creating through one cannot escape root
        try:
            link = os.readlink(target)
        except OSError:
            break  # not a link
        target = os.path.normpath(os.path.join(os.path.realpath(os.path.dirname(target)), link))
    if os.path.exists(target):
        target = os.path.realpath(target)
    elif os.path.isdir(os.path.dirname(target)):
        target = os.path.join(os.path.realpath(os.path.dirname(target)), os.path.basename(target))
    if target != real_root and not target.startswith(real_root.rstrip(os.sep) + os.sep):
        raise fail("outside", path)
    return target


def explain_miss(text, lines, wanted, new, path):
    #    a. The new text is already there: a small model repeating an edit that worked. Under 20 code points
    #       it would often be there by chance.
    if len(strip(new)) >= 20 and new in text:
        return fail("already", path)
    #    b. Line numbers copied from a file listing.
    numbered = all(LINE_NUMBER.match(line) or not strip(line) for line in wanted)
    if numbered and find_lines(lines, [LINE_NUMBER.sub("", line) for line in wanted], rstrip):
        return fail("numbers", path)
    #    c. Different indentation: quote the first line that differs.
    found = find_lines(lines, wanted, strip)
    if len(found) == 1:
        i = found[0]
        k = next(k for k, line in enumerate(wanted) if rstrip(lines[i + k]) != rstrip(line))
        return fail("indent", path, i + 1, i + k + 1, quote(lines[i + k].removesuffix("\r")), quote(wanted[k]))
    #    d. Point at the first file line that contains the first non-blank line of old.
    first = next((strip(line) for line in wanted if strip(line)), "")
    for n, line in enumerate(lines):
        if first and first in line:
            return fail("near", path, n + 1, quote(line.removesuffix("\r")))
    return fail("not_found", path)


def find_lines(lines, wanted, key):
    # Start indexes where `wanted` equals consecutive `lines` once both go through `key`.
    keys = [key(line) for line in wanted]
    if all(k == "" for k in keys):
        return []  # blank lines alone match far too many places
    file_keys = [key(line) for line in lines]
    return [i for i in range(len(lines) - len(keys) + 1) if file_keys[i:i + len(keys)] == keys]


def save(target, text, result, eol):
    # Keep the final newline if the file had one: models often drop it when they edit the last line.
    if text.endswith("\n") and result and not result.endswith("\n"):
        result += eol
    # Write a new file beside the target and rename it over, so a crash leaves the old file or the new one.
    # The temporary name is random, and O_EXCL creates it only if nothing has that name, not even a link,
    # so a planted link cannot send the write outside the project.
    temp = "%s.%s.edit-tmp" % (target, secrets.token_hex(8))
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
    try:
        with os.fdopen(fd, "wb") as f:
            if os.path.exists(target):
                os.chmod(f.fileno(), os.stat(target).st_mode & 0o7777)  # keep the file's permissions
            f.write(result.encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, target)
    except OSError:
        if os.path.lexists(temp):
            os.remove(temp)
        raise


def fail(key, *values):
    return EditFileError("edit_file: " + ERRORS[key].format(*values))


def quote(line):
    # The line as a JSON string, so a tab shows as \t.
    return json.dumps(line if len(line) <= MAX_LINE_CHARS else line[:MAX_LINE_CHARS] + " [...]", ensure_ascii=False)


def rstrip(line):
    return line.rstrip(SPACE)


def strip(line):
    return line.strip(SPACE)
