# output_style - turn the user's choice of reply style into the style section of the system prompt.
#
#   style = output_style("concise")                       # a built-in name, or the path of a style file
#   role = CORE + "\n\n" + style["section"]               # CORE holds the safety and tool rules; never replaced
#   new = switch_style(prompt, style["section"], "explanatory")  # mid-session: new prompt, so a cache miss
#   found = list_styles(".agents/output-styles")          # built-ins, then the folder's *.md files
#
# Returns {"name", "description", "path", "section"}; switch_style adds "prompt" and "changed".
# Independent reference code. Not the source of any product.

import os

SPACE = " \t\r\n"  # spelled out, so all three languages strip the same characters
HEADING = ("# How to write your replies\n\n"
           "These rules change only how you write your replies. Every rule above still applies.\n\n")
BUILT_IN = (  # (name, description, text): each replaces the others, so each stands alone
    ("default", "Clear, complete replies: the result first, then the detail.",
     "Start with the answer or the result, then give the detail that supports it. Use short paragraphs, "
     "and lists where there are several items. Put code, commands and file paths in backticks. After a "
     "change, say what you changed and how you checked it. If you are not sure of something, say so."),
    ("concise", "Short replies: the result first, no preamble or recap.",
     "Keep replies short. The first sentence gives the result or the answer, and a simple question gets "
     "one to three sentences. Leave out greetings, step-by-step narration and closing summaries. Still "
     "write in full whatever the user asks for, and any error, failing test or warning they need in "
     "order to act safely."),
    ("explanatory", "Adds a short Why: note on the choices behind each change.",
     "Start with the answer or the result, and put code, commands and file paths in backticks. Then add "
     "a short note that starts with \"Why:\" and gives one to three points on the choices you made and "
     "what in this project led to them, one sentence each. Leave the note out of one-line answers."),
)
KEYS = ("name", "description")
MAX_NAME_CHARS = 64
MAX_DESCRIPTION_CHARS = 200


class OutputStyleError(Exception):
    pass


def output_style(choice, max_bytes=4000):
    if max_bytes < 1:
        raise OutputStyleError("output_style: max_bytes must be 1 or more")
    if not isinstance(choice, str) or not choice.strip(SPACE):
        raise OutputStyleError("output_style: choice must not be empty")
    # 1. A built-in name, in any letter case, gives its fixed text.
    for name, description, text in BUILT_IN:
        if choice.strip(SPACE).lower() == name:
            return {"name": name, "description": description, "path": "", "section": HEADING + text}
    # 2. Anything else is the path of a style file.
    if not os.path.exists(choice):
        names = ", ".join(b[0] for b in BUILT_IN)
        raise OutputStyleError('output_style: no built-in style or style file named "%s". Built-in styles: %s'
                               % (choice, names))
    style, reason = read_style(choice, max_bytes)
    if reason:
        raise OutputStyleError("output_style: " + choice + ": " + reason)
    return style


def list_styles(folder, max_bytes=4000):
    if max_bytes < 1:
        raise OutputStyleError("list_styles: max_bytes must be 1 or more")
    styles = [{"name": name, "description": description, "path": ""} for name, description, _ in BUILT_IN]
    skipped, owner = [], {}  # owner: lower-case name -> path of the file that has it
    # 5. List the folder's own *.md files in name order, one level deep. A missing folder is no error.
    if not os.path.isdir(folder):
        return {"styles": styles, "skipped": skipped}
    try:
        entries = sorted(os.listdir(folder))
    except OSError:
        return {"styles": styles, "skipped": [{"path": folder, "reason": "cannot be read"}]}
    for entry in entries:
        if entry.startswith(".") or not entry.endswith(".md"):
            continue  # hidden files such as editor backups, and files that are not styles
        path = os.path.join(folder, entry)
        # 6. Read each file. A bad one is skipped with its reason, never fatal; the first of a name wins.
        style, reason = read_style(path, max_bytes)
        if not reason and style["name"].lower() in owner:
            reason = 'the name "%s" is already used by %s' % (style["name"], owner[style["name"].lower()])
        if reason:
            skipped.append({"path": path, "reason": reason})
            continue
        owner[style["name"].lower()] = path
        styles.append({"name": style["name"], "description": style["description"], "path": path})
    return {"styles": styles, "skipped": skipped}


def switch_style(prompt, current, choice, max_bytes=4000):
    # 7. The current section must be in the prompt exactly once, or the swap could hit the wrong text.
    count = prompt.count(current) if current else 0
    if count == 0:
        raise OutputStyleError("switch_style: the current style section is not in the system prompt")
    if count > 1:
        raise OutputStyleError("switch_style: the current style section is in the system prompt more than once")
    # 8. Swap in the new section. A changed prompt means the next request misses the prompt cache.
    style = output_style(choice, max_bytes)
    new_prompt = prompt.replace(current, style["section"])
    return dict(style, prompt=new_prompt, changed=new_prompt != prompt)


def read_style(path, max_bytes):
    # 3. Read the file: size checked before reading, UTF-8, front matter between two "---" lines.
    #    Returns (style, "") or (None, the reason the file cannot be used).
    if not os.path.isfile(path):
        return None, "not a file"
    size = os.path.getsize(path)
    if size > max_bytes:
        return None, "the file is %d bytes, over the limit of %d" % (size, max_bytes)
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return None, "cannot be read"
    try:
        text = data.decode("utf-8").removeprefix("﻿")  # some Windows editors start files with a BOM
    except UnicodeDecodeError:
        return None, "not UTF-8 text"
    lines = [line.removesuffix("\r") for line in text.split("\n")]
    if lines[0].strip(SPACE) != "---":
        return None, 'no front matter: the first line must be "---"'
    end = next((i for i in range(1, len(lines)) if lines[i].strip(SPACE) == "---"), 0)
    if not end:
        return None, 'the front matter is not closed with a "---" line'
    fields, reason = front_matter(lines, end)
    if reason:
        return None, reason
    # 4. Check the fields and the body; the body becomes the section.
    name, description = fields.get("name", ""), fields.get("description", "")
    if not name:
        return None, "no name in the front matter"
    if len(name) > MAX_NAME_CHARS:
        return None, "the name is over %d characters" % MAX_NAME_CHARS
    if name.lower() in (b[0] for b in BUILT_IN):
        return None, 'the name "%s" is already a built-in style' % name
    if not description:
        return None, "no description in the front matter"
    if len(description) > MAX_DESCRIPTION_CHARS:
        return None, "the description is over %d characters" % MAX_DESCRIPTION_CHARS
    body = "\n".join(lines[end + 1:]).strip(SPACE)
    if not body:
        return None, "no instructions after the front matter"
    return {"name": name, "description": description, "path": path, "section": HEADING + body}, ""


def front_matter(lines, end):
    # Plain "key: value" lines between lines[0] and lines[end]; blank lines and # comments are skipped.
    # Returns (fields, "") or ({}, the reason). Line numbers in reasons count from 1, as editors do.
    fields = {}
    for i in range(1, end):
        line = lines[i]
        if not line.strip(SPACE) or line.startswith("#"):
            continue
        key, colon, value = line.partition(":")  # only the first colon, so values may hold colons
        if not colon or not key.strip(SPACE) or line[0] in " \t":
            return {}, 'line %d of the front matter is not "key: value"' % (i + 1)
        key, value = key.strip(SPACE), value.strip(SPACE)
        if key not in KEYS:
            return {}, 'unknown key "%s" on line %d. The keys are name and description' % (key, i + 1)
        if key in fields:
            return {}, '"%s" is given twice' % key
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1].strip(SPACE)  # one pair of quotes around the value, without escapes
        fields[key] = value
    return fields, ""
