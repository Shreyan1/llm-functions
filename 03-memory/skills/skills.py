# skills - find Agent Skills (folders with a SKILL.md), index them for the system prompt, load one by name.
#
#   found = skills([project + "/.agents/skills", home + "/.agents/skills"])   # earlier folders win a name clash
#   system += "\n\n" + found["text"]; tools.append(found["tool"])            # tool is None when there are no skills
#   result = load_skill(found["skills"], call["function"]["arguments"])     # result["content"] is the tool result
#
# Returns {"text", "tool", "skills": [{"name", "description", "path"}], "skipped": [{"path", "reason"}]}.
# Independent reference code. Not the source of any product.

import json
import os
import re

SPACE = " \t\r\n"  # what counts as whitespace, spelled out so all three languages agree
NAME_CHARS = "abcdefghijklmnopqrstuvwxyz0123456789-"
MAX_NAME_CHARS = 64  # this limit and the next come from the Agent Skills specification
MAX_DESCRIPTION_CHARS = 1024
MIN_DESCRIPTION_CHARS = 40  # the index shortens descriptions down to this, and only then drops skills
LINE_EXTRA = 5  # "\n- " before a name and ": " after it
BLOCK = ("|", ">", "|-", ">-", "|+", ">+")  # YAML block scalars: the text is on the indented lines below
TRUE = ("true", "yes", "on")
INTRO = ("Skills are instructions for particular tasks. When a task matches a skill below, call load_skill "
         "with its name before you start, then follow the instructions it returns. Skills you can load:")
HOW = 'load_skill needs a JSON object such as {"name": "%s"}. Skills you can load: %s.'


class SkillsError(Exception):
    pass


def skills(folders, max_index_chars=4000, max_skill_bytes=20000):
    if max_index_chars < 1:
        raise SkillsError("skills: max_index_chars must be 1 or more")
    if max_skill_bytes < 1:
        raise SkillsError("skills: max_skill_bytes must be 1 or more")
    found, skipped, owner = [], [], {}  # owner: name -> path of the skill that has it
    for folder in folders:
        # 1. List the skill folders: each visible subfolder holding a SKILL.md, in name order.
        if not os.path.isdir(folder):
            continue  # agents look in several places, and most of them do not exist
        try:
            entries = sorted(os.listdir(folder))
        except OSError:
            skipped.append({"path": folder, "reason": "cannot be read"})
            continue
        for entry in entries:
            path = os.path.join(folder, entry, "SKILL.md")
            if entry.startswith(".") or not os.path.exists(path):
                continue  # hidden folders such as .git, and files or folders that are not skills
            # 2. Read and check each skill. A bad one is reported and skipped, never fatal.
            fields, _, reason = read_skill(path, max_skill_bytes)
            reason = reason or check(fields, entry)
            name = fields.get("name") or ""
            if not reason and name in owner:
                reason = "name already used by " + owner[name]  # the earlier folder wins
            if reason:
                skipped.append({"path": path, "reason": reason})
                continue
            owner[name] = path
            found.append({"name": name, "description": fields["description"], "path": path})
    text = fit_index(found, max_index_chars, skipped)
    tool = load_skill_tool([s["name"] for s in found]) if found else None
    return {"text": text, "tool": tool, "skills": found, "skipped": skipped}


def fit_index(found, max_chars, skipped):
    # 3. Fit the index into max_chars. Drop skills from the end only if 40 characters each will not fit,
    #    then cut the longest descriptions to one shared limit, so short ones stay whole.
    base = len(INTRO) + sum(LINE_EXTRA + len(s["name"]) for s in found)
    need = base + sum(min(len(s["description"]), MIN_DESCRIPTION_CHARS) for s in found)
    while found and need > max_chars:
        gone = found.pop()
        skipped.append({"path": gone["path"], "reason": "no room in the index"})
        base -= LINE_EXTRA + len(gone["name"])
        need -= LINE_EXTRA + len(gone["name"]) + min(len(gone["description"]), MIN_DESCRIPTION_CHARS)
    if not found:
        return ""
    room, limit = max_chars - base, MAX_DESCRIPTION_CHARS
    lengths = sorted(len(s["description"]) for s in found)
    for i, length in enumerate(lengths):
        share = room // (len(lengths) - i)  # an even share of what is left for this and every longer one
        if length > share:
            limit = share
            break
        room -= length
    return "\n".join([INTRO] + ["- %s: %s" % (s["name"], clip(s["description"], limit)) for s in found])


def load_skill(found, arguments, max_skill_bytes=20000):
    if max_skill_bytes < 1:
        raise SkillsError("load_skill: max_skill_bytes must be 1 or more")
    if not found:
        raise SkillsError("load_skill: there are no skills to load")
    by_name = {s["name"]: s for s in found}
    names = ", ".join(by_name)
    # 4. Read the name. Small models send "", a bare string, plain text, or "skill" in place of "name".
    try:
        args = json.loads(arguments) if arguments.strip(SPACE) else ""
    except ValueError:
        args = arguments  # not JSON, so take the text itself as the name
    if isinstance(args, dict):
        args = next((args[key] for key in ("name", "skill") if isinstance(args.get(key), str)), "")
    if not isinstance(args, str) or not args.strip(SPACE):
        return {"name": "", "content": HOW % (found[0]["name"], names)}
    # 5. Match it, forgiving case, a leading / $ or @, and spaces or underscores for hyphens.
    asked = args.strip(SPACE).lstrip("/$@").lower().replace(" ", "-").replace("_", "-")
    skill = by_name.get(asked)
    if not skill:
        return {"name": "", "content": 'No skill is named "%s". Skills you can load: %s.'
                % (clip(args.strip(SPACE), 60), names)}
    # 6. Read SKILL.md again, so edits since the start count, and return its body without the front matter.
    _, body, reason = read_skill(skill["path"], max_skill_bytes)
    if reason:
        return {"name": "", "content": 'The skill "%s" could not be loaded: %s.' % (skill["name"], reason)}
    head = '<skill name="%s">\nSkill folder: %s\nRelative paths in these instructions start from that folder.'
    content = head % (skill["name"], os.path.dirname(skill["path"])) + "\n\n" + body + "\n</skill>"
    return {"name": skill["name"], "content": content}


def load_skill_tool(names):
    # A fresh definition each call. The enum keeps the model to names that exist.
    return {"type": "function", "function": {
        "name": "load_skill",
        "description": "Load the full instructions of one skill listed in the system prompt. "
                       "Call it when a task matches the skill's description, before you start the task.",
        "parameters": {"type": "object", "properties": {
            "name": {"type": "string", "enum": names, "description": "The skill's name, exactly as listed."},
        }, "required": ["name"]},
    }}


def read_skill(path, max_bytes):
    # Returns (front matter fields, body, "") or ({}, "", the reason the file cannot be used).
    if not os.path.exists(path):
        return {}, "", "not found"
    if not os.path.isfile(path):
        return {}, "", "not a file"
    if os.path.getsize(path) > max_bytes:
        return {}, "", "over the size limit"  # checked before reading, so a huge file is never read
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return {}, "", "cannot be read"
    try:
        text = data.decode("utf-8").removeprefix("﻿")  # some Windows editors start files with a BOM
    except UnicodeDecodeError:
        return {}, "", "not UTF-8 text"
    lines = [line.removesuffix("\r") for line in text.split("\n")]
    if lines[0].rstrip(SPACE) != "---":
        return {}, "", "no front matter"
    end = next((i for i in range(1, len(lines)) if lines[i].rstrip(SPACE) == "---"), 0)
    if not end:
        return {}, "", "front matter is not closed"
    body = "\n".join(lines[end + 1:]).strip(SPACE)
    if not body:
        return {}, "", "no instructions after the front matter"
    return front_matter(lines[1:end]), body, ""


def front_matter(lines):
    # Top-level "key: value" lines; indented lines continue the key above. Enough YAML for these fields.
    parts, key = {}, ""
    for line in lines:
        if not line.strip(SPACE) or line.lstrip(SPACE).startswith("#"):
            continue
        if line[0] in " \t":
            if key:
                parts[key].append(line.strip(SPACE))
            continue
        key, _, value = line.partition(":")  # only the first colon, so "Use when: ..." stays whole
        key = key.strip(SPACE)
        parts[key] = [value.strip(SPACE)]
    return {key: scalar(values) for key, values in parts.items()}


def check(fields, folder):
    # The reason a skill breaks the specification, or "".
    for key in ("name", "description"):
        if key in fields and fields[key] is None:
            return key + " is not a valid quoted string"
    name, description = fields.get("name") or "", fields.get("description") or ""
    if not name:
        return "no name"
    if (len(name) > MAX_NAME_CHARS or name[0] == "-" or name[-1] == "-" or "--" in name
            or any(c not in NAME_CHARS for c in name)):
        return "name must be 1 to 64 lowercase letters, digits and single hyphens"
    if name != folder:
        return 'name "%s" does not match the folder name' % name
    if not description:
        return "no description"
    if len(description) > MAX_DESCRIPTION_CHARS:
        return "description is over 1024 characters"
    if (fields.get("disable-model-invocation") or "").lower() in TRUE:
        return "disable-model-invocation is set"
    return ""


def scalar(values):
    # One YAML value as one line of text, or None for a broken quoted string.
    text = " ".join(values)
    if text.startswith('"'):
        try:
            text = json.loads(text)  # a JSON string is a YAML double-quoted string
        except ValueError:
            return None
    elif text.startswith("'"):
        if len(text) < 2 or not text.endswith("'"):
            return None
        text = text[1:-1].replace("''", "'")
    elif values[0] in BLOCK:
        text = " ".join(values[1:])
    else:
        text = text.split(" #")[0]  # a comment after a plain value
    return " ".join(p for p in re.split("[ \t\r\n]+", text) if p)


def clip(text, limit):
    return text if len(text) <= limit else text[:limit - 3] + "..."
