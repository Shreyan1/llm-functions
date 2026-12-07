# permission_rules - decide whether a tool call is allowed, needs the user's approval, or is denied.
#
#   rules = {"allow": ["read_file", "shell(git status*)"], "ask": [], "deny": ["edit_file(.env)"]}
#   call = message["tool_calls"][0]["function"]
#   verdict = check_permission(call["name"], call["arguments"], rules, root="/home/me/project")
#
# Returns {"decision": "allow" | "ask" | "deny", "rule": "...", "reason": "..."}; raises on a malformed rule.
# Matching shell text is a convenience, not a security boundary. Run tools in a sandbox.
# Independent reference code. Not the source of any product.

import json
import re

# tool name -> (the argument a rule's pattern is matched against, how it is matched)
# rule: allow R6 because this table is only read; check_permission never writes to `fields`
DEFAULT_FIELDS = {"shell": ("command", "shell"), "bash": ("command", "shell"), "read_file": ("path", "path"),
                  "write_file": ("path", "path"), "edit_file": ("path", "path"), "list_files": ("path", "path")}
# Strictness. 1 is kept for "allowed only by the default", which outranks "allowed by a rule".
RANK = {"allow": 0, "ask": 2, "deny": 3}  # rule: allow R6 because this table is only read
SPACE = " \t\r\n"
# What the rules cannot see into, by level: 1 redirection, 2 assignment, 3 substitution, 4 unclosed;
# 5 is for paths: outside the root, where only a rule that names the path may allow it.
HIDDEN = ("",
          "The command redirects input or output with < or >, which these rules cannot check, "
          "so it needs the user's approval.",
          "The command sets environment variables before it runs, which these rules cannot check, "
          "so it needs the user's approval.",
          "The command contains $(...), backticks or <(...), which these rules cannot check, "
          "so it needs the user's approval.",
          "The command has an unclosed quote or an unbalanced bracket, "
          "so it cannot be checked and needs the user's approval.",
          "The path is outside the project and no rule names it, so it needs the user's approval.")
BAD_JSON = ("The arguments are not a valid JSON object, so the call cannot be checked; "
            "send them again as a JSON object.")


class PermissionRulesError(Exception):
    pass


def check_permission(tool_name, arguments, rules, default="ask", fields=None, root=""):
    fields = DEFAULT_FIELDS if fields is None else fields
    if default not in RANK:
        raise fail('the default must be "allow", "ask" or "deny", not "' + str(default) + '"')

    # 1. Parse every rule, so a broken rule is reported even when this call does not need it.
    if not isinstance(rules, dict):
        raise fail("rules must be an object with allow, ask and deny lists")
    for key in rules:
        if key not in RANK:
            raise fail('unknown rule list "' + key + '"; use allow, ask and deny')
    parsed = []  # (decision, text, tool, pattern or None, anywhere)
    for decision in RANK:
        if not isinstance(rules.get(decision, []), list):
            raise fail('the "' + decision + '" rules must be a list')
        parsed += [(decision, rule) + parse_rule(rule, fields, root) for rule in rules.get(decision, [])]

    # 2. Read the arguments. Some local models send "" for a tool without arguments.
    try:
        args = json.loads(arguments if arguments.strip(SPACE) else "{}", parse_constant=int)  # int() rejects NaN
    except ValueError:
        args = None
    if not isinstance(args, dict):
        return {"decision": "deny", "rule": "", "reason": BAD_JSON}

    # 3. Turn the designated argument into the subjects: the separate commands, or one path.
    name, kind = fields.get(tool_name, ("", ""))
    value = args.get(name)
    subjects, hidden = [""], 0  # a tool with no designated argument has one subject; only bare rules match it
    if kind == "shell" and isinstance(value, str):
        subjects, hidden = split_command(value)
    elif tool_name in fields:
        subjects = [normalise_path(value, root)] if isinstance(value, str) and value.strip(SPACE) else []
    if not subjects:
        reason = 'The call has no usable "' + name + '" argument, so it cannot be checked.'
        return {"decision": "deny", "rule": "", "reason": reason}

    # 4. Each subject takes its strictest matching rule, else the default. The strictest subject decides.
    worst, used = (-1, "", "", ""), []
    for subject in subjects:
        decision, rule, best, named = default, "", -1, False
        for d, text, tool, pattern, anywhere in parsed:
            if tool == tool_name and (pattern is None or matches(pattern, subject, kind == "path", anywhere)):
                named = named or pattern is not None
                if RANK[d] > best:
                    decision, rule, best = d, text, RANK[d]
        if kind == "path" and outside(subject) and not named:
            hidden = 5  # a bare rule or the default never allows a path outside the root
        rank = 1 if decision == "allow" and not rule else RANK[decision]
        if rank > worst[0]:
            worst = (rank, decision, rule, subject)
        if rule not in used:
            used.append(rule)  # name each rule once

    # 5. Never allow a hidden command or an outside path no rule names. Else say which rule or default decided.
    return explain(worst, used, kind, hidden)


def explain(worst, used, kind, hidden):
    # The verdict for the strictest subject, (rank, decision, rule, subject), with its reason in words.
    rank, decision, rule, subject = worst
    command = 'the command "' + subject + '"' if kind == "shell" else ""
    shown = " for " + command if command else ""
    if rank <= 1 and hidden:
        decision, rule, reason = "ask", "", HIDDEN[hidden]
    elif rank == 0:
        rule, reason = ", ".join(used), "Allowed by " + " and ".join('the rule "' + u + '"' for u in used) + "."
    elif not rule:
        reason = "No rule matches " + (command or "this call") + ', so the default "' + decision + '" applies.'
    elif decision == "deny":
        reason = 'Denied by the rule "' + rule + '"' + shown + "."
    else:
        reason = 'The rule "' + rule + "\" requires the user's approval" + shown + "."
    return {"decision": decision, "rule": rule, "reason": reason}


def fail(message):
    return PermissionRulesError("check_permission: " + message)


def parse_rule(rule, fields, root):
    # `tool` or `tool(pattern)` -> (tool, pattern or None, anywhere); anything else is an error.
    if not isinstance(rule, str):
        raise fail("every rule must be a string")
    bad = 'the rule "' + rule + '" '
    tool, opened, rest = rule.partition("(")
    if not re.fullmatch(r"[\w.-]+", tool, re.ASCII):
        raise fail(bad + ("has unbalanced parentheses" if not opened and ")" in rule else "has an invalid tool name"))
    if not opened:
        return (tool, None, False)
    pattern = rest[:-1]
    if not rule.endswith(")") or pattern.count("(") != pattern.count(")"):
        raise fail(bad + "has unbalanced parentheses")
    if not pattern.strip(SPACE):
        raise fail(bad + "has an empty pattern")
    if pattern.strip(SPACE) != pattern:
        raise fail(bad + "has a pattern that starts or ends with a space")
    if tool not in fields:
        raise fail(bad + 'has a pattern, but "' + tool + '" has no designated argument')
    kind = fields[tool][1]
    if kind == "path":  # a path pattern without "/" matches the file name at any depth, as in .gitignore
        return (tool, normalise_path(pattern, root), "/" not in pattern)
    if kind != "shell":
        raise fail('the tool "' + tool + '" has an unknown kind "' + kind + '"')
    parts, hidden = split_command(pattern)
    if len(parts) != 1 or hidden >= 3:  # a pattern the splitter cuts in two could never match one command
        raise fail(bad + "must describe one command, without ; & | $( or backticks")
    if hidden == 2:  # commands are matched without their leading assignments, so a pattern must be too
        raise fail(bad + "must not start with a NAME=value assignment")
    return (tool, parts[0], False)  # matched in the same form as commands: no quotes, single spaces


def split_command(command):
    # Cut a command line into commands, each with its words joined by one space and its quotes and
    # escaping backslashes removed, so r'm' and \rm read as rm. Returns (commands, hidden level as in HIDDEN).
    commands, hidden = [[""]], 0  # commands[-1][-1] is the word being read
    stack = []  # what closes each open quote, $( ( <( or backtick: ' " ) or `
    i = 0
    while i < len(command):
        c, after, top = command[i], command[i + 1:i + 2], stack[-1] if stack else ""
        if c == top:
            stack.pop()  # the end of a quote, $( ( <( or a backtick
            if c in ")`":
                commands.append([""])
        elif top == "'":
            commands[-1][-1] += c
        elif c == "\\":
            commands[-1][-1] += after  # an escaped character is never an operator
            i += 1
        elif c == "`" or (c in "$<>" and after == "("):
            # $( ) and backticks run a command even inside double quotes; <( ) and >( ) run one too.
            hidden = max(hidden, 3)
            stack.append(c if c == "`" else ")")
            commands.append([""])
            i += 0 if c == "`" else 1
        elif top == '"':
            commands[-1][-1] += c
        elif c == "'" or c == '"':
            stack.append(c)  # the start of a quote
        elif c in "<>" or (c == "&" and after == ">"):
            # > file, >> file, < file and &> file are redirections; 2>&1 only copies a descriptor.
            copy = c != "&" and after == "&" and "0" <= command[i + 2:i + 3] <= "9"
            hidden = max(hidden, 0 if copy else 1)
            commands[-1][-1] += c
            if after == "&" or after == ">":  # so the & of 2>&1 or the > of &> is not read again
                commands[-1][-1] += after
                i += 1
        elif c in "();&|\n":
            # && || | |& ; & newline and subshell brackets all separate commands
            if c == "(":
                stack.append(")")
            if c == ")":
                hidden = 4  # a ")" with nothing open
            commands.append([""])
        elif c in " \t\r":
            commands[-1].append("")  # the end of a word
        else:
            commands[-1][-1] += c
        i += 1
    if stack:
        hidden = 4
    result = []
    for words in commands:
        words = [w for w in words if w]
        n = 0
        while n < len(words) and re.match(r"[A-Za-z_][A-Za-z0-9_]*=", words[n]):
            n += 1  # leading NAME=value assignments are not the command
        if 0 < n < len(words):
            words, hidden = words[n:], max(hidden, 2)
        if words:
            result.append(" ".join(words))
    return result, hidden


def clean_path(path):
    # Resolve . and .. by text alone.
    absolute = path.startswith("/")
    stack = []
    for segment in path.split("/"):
        if segment == ".." and stack and stack[-1] != "..":
            stack.pop()
        elif segment not in ("", ".") and (segment != ".." or not absolute):
            stack.append(segment)  # at the top of an absolute path, /.. is /
    return ("/" if absolute else "") + "/".join(stack) or "."


def normalise_path(path, root):
    # Clean the path, then make a path inside `root` relative to it.
    result = clean_path(path)
    if root and result.startswith("/"):
        prefix = clean_path(root).rstrip("/") + "/"
        if (result + "/").startswith(prefix):
            return result[len(prefix):] or "."  # the root itself becomes "."
    return result


def outside(path):
    # A normalised path outside the root: "..", or one that starts with "/" or "../".
    return (path + "/").startswith(("/", "../"))


def matches(pattern, text, path, anywhere):
    # The whole text must match. `*` is any characters; in a path it stops at "/", and `**` crosses "/".
    # A relative pattern never matches outside the root: a path that is "..", or starts with "/" or "../".
    if path and outside(text) and not outside(pattern):
        return False
    if anywhere:
        text = text[text.rfind("/") + 1:]  # match the file name only
    can = [True] + [False] * len(text)  # can[j]: the pattern so far matches the first j characters
    i = 0
    while i < len(pattern):
        c = pattern[i]
        cross = c == "*" and (not path or pattern[i + 1:i + 2] == "*")
        i += 2 if cross and path else 1
        nxt = [False] * (len(text) + 1)
        for j in range(len(text) + 1):
            if c == "*":
                nxt[j] = can[j] or (j > 0 and nxt[j - 1] and (cross or text[j - 1] != "/"))
            else:
                nxt[j] = j > 0 and can[j - 1] and text[j - 1] == c
        can = nxt
    return can[len(text)]
