# read_and_search - the read-only file tools for a model: read a file, search file contents, find files by name.
#
#   reply = llm(messages, read_and_search_tools())                   # the three definitions the model reads
#   call = reply["message"]["tool_calls"][0]["function"]
#   text = read_and_search(call["name"], call["arguments"], root="/my/project")
#
# name and arguments come from the tool call. Returns a text for the model. Raises ReadAndSearchError, whose text
# is for the model too. No model calls. Every path stays inside root.
# Independent reference code. Not the source of any product.

import json
import os


def read_and_search_tools():
    text, number, yes_no = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}
    return [{"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": properties, "required": [next(iter(properties))]}}} for name, description,
        properties in (
        ("read_file", "Read a text file. Each line starts with its number and | , which are not part of the file. "
         "A long file comes in parts, and the reply says which start_line to read next.",
         {"path": dict(text, description="Path of the file, relative to the project folder."),
          "start_line": dict(number, description="First line to read, counting from 1. Default 1."),
          "end_line": dict(number, description="Last line to read. Default: the end of the file.")}),
        ("search_files", "Search inside files and list each matching line as path:line: text. pattern is a regular "
         "expression with . * + ? \\d \\w \\s ^ $ and |, but no ( ) or [ ], unless literal is true. A pattern with "
         "no capital letters ignores case. Skips .git, node_modules and the like.",
         {"pattern": dict(text, description="What to look for, such as def main or TODO|FIXME."),
          "path": dict(text, description="File or folder to search in. Default: the whole project."),
          "literal": dict(yes_no, description="Match pattern as plain text. Default false.")}),
        ("find_files", "Find files by name in a folder and all the folders inside it, and list their paths. In "
         "pattern, * matches any run of characters and ? any one character, such as *.py or test_*.py. "
         "Case is ignored.",
         {"pattern": dict(text, description="A file name pattern, such as *.py. Folders go in path."),
          "path": dict(text, description="Folder to look in. Default: the whole project.")}))]


MAX_LINE_CHARS = 500  # a longer line is minified or generated, and would flood a small context
MAX_QUOTE_CHARS = 60  # model text quoted back in an error is cut to this
SKIP_DIRS = (".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", ".tox", "target")
DIGIT, WORD, BLANK = ((48, 57),), ((48, 57), (65, 90), (95, 95), (97, 122)), ((9, 13), (32, 32))
CLASSES = {"d": DIGIT, "w": WORD, "s": BLANK}  # rule: allow R6 because this table is only read
EXAMPLES = {"read_file": '{"path": "src/app.py"}',  # rule: allow R6 because this table is only read
            "search_files": '{"pattern": "def main"}', "find_files": '{"pattern": "*.py"}'}
KINDS = {  # rule: allow R6 because this table is only read
    "string": (str, "text in quotes"), "boolean": (bool, "true or false, without quotes"),
    "integer": (int, "a line number of 1 or more, without quotes, such as 10")}
ERRORS = {  # rule: allow R6 because this table is only read. Every error text; each {} is filled in order
    "limits": "max_lines, max_bytes, max_results and max_files must each be 1 or more.",
    "no_tool": "there is no tool called {}. The tools are read_file, search_files and find_files.",
    "not_json": "the arguments are not a JSON object. Send one such as {}.",
    "missing": "{} is missing or empty. Send arguments such as {}.",
    "type": "{} must be {}.",
    "outside": "{} is outside the project folder. Give a path inside it, relative to the project folder.",
    "not_found": "{} does not exist. Use find_files to look for it by name.",
    "is_dir": "{} is a folder, not a file. Use find_files with path {} to list its files.",
    "binary": "{} is not a text file (it is not UTF-8, or it has zero bytes), so it cannot be shown.",
    "order": "end_line {} is before start_line {}.",
    "past_end": "start_line {} is past the end of {}, which has {} lines.",
    "name_only": "the pattern {} has a /, but it matches file names only. Put the folder in path instead, such as "
                 '{"pattern": "*.py", "path": "src"}.',
    "syntax": "the pattern has {}, which is not supported. It may use . * + ? \\d \\w \\s ^ $ and |. "
              "Put \\ before a character to match it as itself, or set literal to true.",
}


class ReadAndSearchError(Exception):
    pass


def read_and_search(name, arguments, root=".", max_lines=2000, max_bytes=20000, max_results=100, max_files=20000):
    if min(max_lines, max_bytes, max_results, max_files) < 1:
        raise fail("read_and_search", "limits")
    # 1. Know the tool, and check its arguments: names, types and the required one.
    if name not in EXAMPLES:
        raise fail("read_and_search", "no_tool", quote(name))
    args = parse_arguments(name, arguments)

    # 2. Resolve the path, following links. Refuse a path that is missing or ends up outside root.
    path = args.get("path") or "."
    real_root, rel, full = resolve(name, root, path)
    if name == "read_file":
        return read_file(args, path, full, max_lines, max_bytes)

    # 3. Walk the files in name order and keep each path, or each line, that matches.
    search = name == "search_files"
    pattern = compile_pattern(args["pattern"], args.get("literal")) if search else glob(args["pattern"])
    fold = not any("A" <= c <= "Z" for c in args["pattern"])  # smart case: no capitals, so case is ignored
    files, stopped = walk(real_root, rel, os.path.isdir(full), max_files)
    rows = []
    for file in files:
        if not search and matches(pattern, file.split("/")[-1], True):
            rows.append(file)
        for n, line in enumerate(read_lines(os.path.join(real_root, file)) or [] if search else [], 1):
            if len(rows) <= max_results and matches(pattern, line, fold):  # a file that is not text is skipped
                rows.append(file + ":" + str(n) + ": " + cut(line))
        if len(rows) > max_results:  # one more than is shown, so the reply can say there are more
            break

    # 4. Cut the list to max_results and max_bytes, and say what was left out.
    shown = fit(rows[:max_results], max_bytes)
    out = rows[:shown] or [("No matches for " if search else "No files match ") + quote(args["pattern"]) + " in "
                           + ("the project" if path == "." else path) + "."]
    what = "matches" if search else "files"
    if shown < len(rows):
        out.append(f"[Showing only the first {shown} {what}. Narrow the path or pattern.]")
    if stopped:
        out.append(f"[Looked at only {max_files} files and folders, so some {what} may be missing.]")
    return "\n".join(out)


def parse_arguments(name, arguments):
    parameters = next(t for t in read_and_search_tools() if t["function"]["name"] == name)["function"]["parameters"]
    try:
        args = json.loads(arguments.strip() or "{}")  # some servers send "" for an empty object
    except ValueError:
        args = None
    if not isinstance(args, dict):
        raise fail(name, "not_json", EXAMPLES[name])
    values = {}
    for key, schema in parameters["properties"].items():
        (wanted, words), value = KINDS[schema["type"]], args.get(key)
        if isinstance(value, float) and value.is_integer():
            value = int(value)  # 10.0, which JSON allows for 10
        if value is None or value == "":
            if key in parameters["required"]:
                raise fail(name, "missing", key, EXAMPLES[name])
            continue  # left out: the default is used
        if type(value) is not wanted or wanted is int and not 1 <= value < 1000000000:
            raise fail(name, "type", key, words)
        values[key] = value
    return values


def resolve(name, root, path):
    real_root = os.path.realpath(root)
    prefix = real_root.rstrip(os.sep) + os.sep
    joined = os.path.normpath(os.path.join(real_root, path))
    full = os.path.realpath(joined) if os.path.exists(joined) else joined  # a link may lead outside
    if full != real_root and not full.startswith(prefix):
        raise fail(name, "outside", path)
    if not os.path.exists(full):
        raise fail(name, "not_found", path)
    return real_root, "" if full == real_root else full[len(prefix):].replace(os.sep, "/"), full


def read_file(args, path, full, max_lines, max_bytes):
    # Number the lines from start_line, at most max_lines of them and max_bytes in all, and say what is left.
    if os.path.isdir(full):
        raise fail("read_file", "is_dir", path, quote(path))
    lines = read_lines(full)
    start, end = args.get("start_line", 1), args.get("end_line")
    if lines is None:
        raise fail("read_file", "binary", path)
    if end is not None and end < start:
        raise fail("read_file", "order", end, start)
    if start > len(lines):
        raise fail("read_file", "past_end", start, path, len(lines))
    last = len(lines) if end is None else min(end, len(lines))
    stop = min(last, start + max_lines - 1)
    rows = [str(n).rjust(len(str(stop))) + "| " + cut(lines[n - 1]) for n in range(start, stop + 1)]
    rows = rows[:fit(rows, max_bytes)]
    shown = start + len(rows) - 1
    more = f" Call read_file with start_line {shown + 1} to read more." if shown < last else ""
    if start > 1 or shown < len(lines):
        rows.append(f"[Showing lines {start}-{shown} of {len(lines)}.{more}]")
    return "\n".join(rows)


def read_lines(full):
    # The lines of a UTF-8 text file without their line endings, or None if it is not text.
    try:
        with open(full, "rb") as f:
            text = f.read().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    lines = text.removesuffix("\n").split("\n")  # the text after the last line ending is not a line
    return None if "\0" in text else [line.removesuffix("\r") for line in lines] if text else []


def walk(real_root, start, is_dir, max_files):
    # Files under start, depth first in name order. Links are not followed and SKIP_DIRS are not entered.
    stack, files, added = [(start, is_dir)], [], 0
    for _ in range(max_files + 1):  # each pass takes one entry, and at most max_files are ever added
        if not stack:
            break
        current, is_dir = stack.pop()
        if not is_dir:
            files.append(current)
            continue
        try:
            with os.scandir(os.path.join(real_root, current)) as found:
                entries = [(e.name, e.is_dir(follow_symlinks=False)) for e in found
                           if e.is_file(follow_symlinks=False) or e.is_dir(follow_symlinks=False)]
        except OSError:
            continue  # a folder that cannot be read is left out
        for entry, sub in sorted(entries, reverse=True):  # reversed, so the first name is taken first
            if added < max_files and not (sub and entry in SKIP_DIRS):
                added += 1
                stack.append((current + "/" + entry if current else entry, sub))
    return files, added == max_files


def compile_pattern(pattern, literal):
    # Alternatives, each a list of atoms [kind, repeat, negate, ranges]. Kind "c" reads one character that is
    # in ranges (or not, when negate); "^" and "$" test the position instead. repeat is "", "?", "*" or "+".
    if literal:
        return [[["c", "", False, ((ord(c), ord(c)),)] for c in pattern]]
    alternatives, atoms, chars, i = [], [], list(pattern), 0
    for _ in range(len(chars)):  # each pass reads at least one character
        if i >= len(chars):
            break
        c, after, i = chars[i], (chars[i + 1:] or [""])[0], i + 1
        if c == "|":
            alternatives, atoms = alternatives + [atoms], []
        elif c in "*+?" and atoms and atoms[-1][0] == "c" and (atoms[-1][1] == "" or c == "?"):
            atoms[-1][1] = atoms[-1][1] or c  # a ? after a repeat makes it lazy, which matches the same lines
        elif c in "*+?":
            raise fail("search_files", "syntax", "a " + c + " that has nothing to repeat")
        elif c in "()[]" or c == "{" and "0" <= after <= "9":
            raise fail("search_files", "syntax", c)
        elif c == "\\" and (after == "" or after.isascii() and after.isalnum() and after not in CLASSES):
            raise fail("search_files", "syntax", "\\" + after)
        else:  # ^ or $, . for any character, \d \w \s, a character after \, or a plain character
            i += 1 if c == "\\" else 0
            code = ord(after if c == "\\" else c)
            ranges = CLASSES[after] if c == "\\" and after in CLASSES else () if c in "^$." else ((code, code),)
            atoms.append([c if c in "^$" else "c", "", c == ".", ranges])
    return alternatives + [atoms]


def glob(pattern):
    # A file name pattern as atoms: * reads any run of characters and ? any one. A leading **/ is dropped,
    # because every folder is looked in anyway.
    pattern = pattern.removeprefix("**/")
    if "/" in pattern:
        raise fail("find_files", "name_only", quote(pattern))
    return [[["^", "", False, ()]] + [["c", "*" if c == "*" else "", True, ()] if c in "*?" else
                                      ["c", "", False, ((ord(c), ord(c)),)] for c in pattern] + [["$", "", False, ()]]]


def matches(alternatives, line, fold):
    # Each alternative runs as a set of states over the line at once: no backtracking, so no slow patterns.
    chars = list(line) + [""]  # "" marks the end of the line
    for atoms in alternatives:
        active = [False] * (len(atoms) + 1)
        for pos, after in enumerate(chars):
            active[0] = True  # a match may start at any position
            code = ord(after) if after else -1
            other = code ^ 32 if fold and ("A" <= after <= "Z" or "a" <= after <= "z") else code  # ASCII only
            for i, (kind, repeat, _, _) in enumerate(atoms):  # steps that read nothing only go forward
                if active[i] and (repeat in ("?", "*") or kind == "^" and pos == 0 or kind == "$" and after == ""):
                    active[i + 1] = True
            if active[-1]:
                return True
            step = [False] * (len(atoms) + 1)
            for i, (kind, repeat, negate, ranges) in enumerate(atoms):
                if active[i] and kind == "c" and after and negate != any(lo <= code <= hi or lo <= other <= hi
                                                                         for lo, hi in ranges):
                    step[i + 1] = True
                    step[i] = step[i] or repeat in ("*", "+")  # stay, to read another
            active = step
    return False


def fit(rows, max_bytes):
    # How many of the first rows fit in max_bytes of UTF-8, one line each; at least one, so a reply is never empty.
    size = 0
    for count, row in enumerate(rows):
        size += len(row.encode("utf-8")) + 1
        if size > max_bytes and count:
            return count
    return len(rows)


def cut(line):
    return line if len(line) <= MAX_LINE_CHARS else line[:MAX_LINE_CHARS] + " [line cut]"


def quote(text):
    # Model text as a JSON string, cut short so an error cannot flood the context.
    return json.dumps(text if len(text) <= MAX_QUOTE_CHARS else text[:MAX_QUOTE_CHARS] + "...", ensure_ascii=False)


def fail(name, key, *values):
    parts = ERRORS[key].split("{}")  # filled in order; not format(), because the texts hold braces of their own
    filled = "".join(str(value) + part for value, part in zip(values, parts[1:], strict=True))
    return ReadAndSearchError(name + ": " + parts[0] + filled)
