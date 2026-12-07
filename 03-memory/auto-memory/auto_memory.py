# auto_memory - short notes the model keeps between sessions: a tool definition, its handler and the prompt text.
#
#   system += "\n\n" + memory_prompt("memory.md")                     # at the start of a session
#   reply = llm(messages, [auto_memory_tool()])                       # the definition the model reads
#   text = auto_memory("memory.md", call["function"]["arguments"])["text"]   # send back as the tool result
#
# Returns {"notes", "text"} and rewrites the file. Raises AutoMemoryError, whose text is for the model.
# Independent reference code. Not the source of any product.

import json
import os
import re

ACTIONS = ("add", "update", "remove")
SPACE = " \t\r\n"  # what counts as whitespace, spelled out so all three languages agree
MIN_CHARS = 8  # shorter than this is a placeholder such as "ok" or "n/a", not a note
MAX_QUOTE_CHARS = 60  # model text quoted back in an error is cut to this
NOTE_NAMES = ("fact", "content", "text", "memory")  # what other tools call the note
KEY_PREFIXES = ("sk-", "sk_", "rk_", "ghp_", "gho_", "ghu_", "ghs_", "github_pat_", "glpat-",
                "xoxb-", "xoxp-", "AKIA", "ASIA", "AIza", "hf_", "npm_", "eyJ")  # well-known key and token starts
SECRET_WORDS = ("password", "passwd", "secret", "token", "api_key", "apikey", "api-key",
                "access_key", "private_key")  # a secret when followed by ":" or "=" and a value
HEADER = "# Memory\n"
PROMPT = ("Notes saved in earlier sessions with the memory tool. They may be out of date, so check a note "
          "before relying on it, and update or remove it with the memory tool when it is wrong.\n\n")
EXAMPLE = '{"action": "add", "note": "The tests need a local Redis server"}'
ERRORS = {  # rule: allow R6 because this table is only read. Every error text; each {} is filled in order
    "not_json": "the arguments are not valid JSON. Send an object such as " + EXAMPLE + ".",
    "not_object": "the arguments must be an object such as " + EXAMPLE + ".",
    "no_action": "the arguments need an \"action\": \"add\", \"update\" or \"remove\".",
    "bad_action": "the action {} is not known. Use \"add\", \"update\" or \"remove\".",
    "renamed": "the note must be called \"note\". Rename {} to \"note\".",
    "no_note": "the {} action needs a \"note\" string with the text to save.",
    "no_old": "the {} action needs an \"old\" string that quotes the saved note it applies to.",
    "short": "the note is too short to be useful. Write one short sentence, such as "
             "\"The tests need a local Redis server\".",
    "long": "the note is {} characters long. Keep it to one line of at most {} characters.",
    "secret": "the note looks like it holds a secret, such as a password, key or token. Never save secrets "
              "in memory. You may save where a secret is kept, such as \"The API key is in .env\".",
    "duplicate": "a saved note already says this: {}. Update or remove that note instead of saving it twice.",
    "full": "memory is full ({} notes). Remove a note that is out of date, or update one, before adding another.",
    "no_match": "no saved note matches {}. Quote words from the note as it is saved.",
    "many_match": "{} matches {} saved notes. Quote more of the note so that only one matches.",
}


class AutoMemoryError(Exception):
    pass


def auto_memory_tool(max_notes=50, max_chars=200):
    return {
        "type": "function",
        "function": {
            "name": "memory",
            "description": (
                "Save short notes that you will see again at the start of future sessions. Save facts that "
                "will still matter later and cannot be read from the project, such as the user's preferences, "
                "corrections the user gave you, or how to run the tests. Do not save secrets such as passwords, "
                "keys or tokens, and do not save details that only matter for the current task. "
                "action \"add\" saves note as a new note. \"update\" replaces the saved note quoted in old "
                "with note. \"remove\" deletes the saved note quoted in old. "
                "Each note is one line of at most %d characters, and at most %d notes are kept."
                % (max_chars, max_notes)
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": list(ACTIONS)},
                    "note": {"type": "string", "description": "The note, one line. Needed for add and update."},
                    "old": {"type": "string",
                            "description": "Words from the saved note to change or remove, enough to pick one."},
                },
                "required": ["action"],
            },
        },
    }


def memory_prompt(path):
    # The notes as text for the next session's prompt; "" when there are none.
    notes = read_notes(path)
    return PROMPT + "\n".join("- " + note for note in notes) if notes else ""


def auto_memory(path, arguments, max_notes=50, max_chars=200):
    if max_notes < 1:
        raise AutoMemoryError("auto_memory: max_notes must be 1 or more")
    if max_chars < MIN_CHARS:
        raise AutoMemoryError("auto_memory: max_chars must be %d or more" % MIN_CHARS)
    # 1. Parse the arguments: a JSON object with an action.
    try:
        args = json.loads(arguments)
    except ValueError:
        raise fail("not_json") from None
    if not isinstance(args, dict):
        raise fail("not_object")
    if not isinstance(args.get("action"), str):
        raise fail("no_action")
    action = args["action"].strip(SPACE).lower()
    if action not in ACTIONS:
        raise fail("bad_action", quote(args["action"]))

    # 2. Read the saved notes, then check the new note: long enough, short enough, no secret.
    notes = read_notes(path)
    keys = [key(saved) for saved in notes]  # the comparison form of each note
    note = check_note(args, action, max_chars) if action != "remove" else ""
    # 3. Find the note that old quotes; remove may name it in note, since it can only mean that one.
    target = -1
    if action != "add":
        old = args.get("old")
        if action == "remove" and not isinstance(old, str):
            old = args.get("note")
        target = find_note(keys, old, action)
    # 4. Refuse a repeat of another note, and a new note when memory is full.
    same = keys.index(key(note)) if note and key(note) in keys else target
    if same != target:
        raise fail("duplicate", quote(notes[same]))
    if action == "add" and len(notes) >= max_notes:
        raise fail("full", len(notes))

    # 5. Apply the change, write the whole file, and say what changed.
    changed = list(notes)
    if action == "add":
        changed.append(note)
        text = "Added note: " + note
    elif action == "update":
        changed[target] = note
        text = "Updated note: " + notes[target] + "\nIt now reads: " + note
    else:
        del changed[target]
        text = "Removed note: " + notes[target]
    write_notes(path, changed)
    return {"notes": changed, "text": text + "\nMemory holds %d of %d notes." % (len(changed), max_notes)}


def check_note(args, action, max_chars):
    note = args.get("note")
    if not isinstance(note, str):
        other = next((name for name in NOTE_NAMES if isinstance(args.get(name), str)), None)
        raise fail("renamed", quote(other)) if other else fail("no_note", action)
    note = " ".join(part for part in re.split("[ \t\r\n]+", note) if part)  # one line, single spaces
    note = note[2:] if note[:2] in ("- ", "* ") else note  # small models often add a list bullet
    if len(note) < MIN_CHARS or not any(c.isalpha() for c in note):
        raise fail("short")
    if len(note) > max_chars:
        raise fail("long", len(note), max_chars)
    if looks_secret(note):
        raise fail("secret")
    return note


def find_note(keys, old, action):
    # The one note whose words equal old's, else the one that contains them in order.
    wanted = key(old) if isinstance(old, str) else ""
    if not wanted:
        raise fail("no_old", action)
    found = [n for n, k in enumerate(keys) if k == wanted]
    if not found:
        found = [n for n, k in enumerate(keys) if (" " + wanted + " ") in (" " + k + " ")]
    if not found:
        raise fail("no_match", quote(old))
    if len(found) > 1:
        raise fail("many_match", quote(old), len(found))
    return found[0]


def looks_secret(note):
    # Simple patterns: a private key block, a well-known key prefix, a password in a URL, "password=...".
    if "-----BEGIN" in note:
        return True
    for word in re.split("[^A-Za-z0-9_-]+", note):  # runs of the characters keys and tokens are made of
        if len(word) >= 20 and word.startswith(KEY_PREFIXES) and any(c.isdigit() for c in word):
            return True
    for word in note.split(" "):
        host = word.partition("://")[2].split("/")[0]  # user:password@host:port, or ""
        if "@" in host and ":" in host.split("@")[0]:
            return True
    lower = note.lower()
    for start in range(len(lower)):
        for name in SECRET_WORDS:
            if lower.startswith(name, start):
                rest = lower[start + len(name):].lstrip(" \"'")
                value = rest[1:].lstrip(" \"'")[:1]
                if rest[:1] in (":", "=") and value.isascii() and value.isalnum():
                    return True
    return False


def key(text):
    # The comparison form: lower-case words of letters and digits, so case and punctuation do not matter.
    return " ".join(re.findall(r"[^\W_]+", text.lower()))  # [^\W_] is a letter or digit in any script


def read_notes(path):
    # Notes are "- " lines. Blank lines and headings are allowed; any other line means it is not our file.
    if not os.path.exists(path):
        return []
    try:
        with open(path, "rb") as f:
            text = f.read().decode("utf-8").removeprefix("﻿")
    except (OSError, UnicodeDecodeError):
        raise AutoMemoryError("auto_memory: cannot read %s as UTF-8 text" % path) from None
    notes = []
    for line in text.split("\n"):
        line = line.strip(SPACE)
        if line[:2] in ("- ", "* "):
            notes.append(line[2:].strip(SPACE))
        elif line and not line.startswith("#"):
            raise AutoMemoryError("auto_memory: %s has a line that is not a note: %s. Give the memory tool "
                                  "a file of its own." % (path, quote(line)))
    return notes


def write_notes(path, notes):
    # Write a new file and rename it over the old one, so a crash never leaves half a file.
    text = HEADER + ("\n" + "".join("- " + note + "\n" for note in notes) if notes else "")
    try:
        with open(path + ".tmp", "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(path + ".tmp", path)
    except OSError:
        raise AutoMemoryError("auto_memory: cannot write %s" % path) from None


def quote(text):
    # Model text as a JSON string, cut short so an error cannot flood the context.
    clipped = text if len(text) <= MAX_QUOTE_CHARS else text[:MAX_QUOTE_CHARS] + "..."
    return json.dumps(clipped, ensure_ascii=False)


def fail(key_name, *values):
    # Fill each {} in order. Not str.format, because the example JSON in the texts has braces of its own.
    parts = ERRORS[key_name].split("{}")
    text = parts[0] + "".join(str(v) + p for v, p in zip(values, parts[1:], strict=True))
    return AutoMemoryError("auto_memory: " + text)
