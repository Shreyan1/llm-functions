# approval_modes - combine the session's approval mode with a rule verdict: run, ask the user, or refuse.
#
#   verdict = check_permission(call["name"], call["arguments"], rules, root=root)   # 06-safety/permission-rules
#   outcome = apply_mode("accept_edits", call["name"], call["arguments"], verdict, root=root)
#   # outcome["decision"] is "run", "ask" or "refuse", and outcome["reason"] is one sentence
#
# Modes: default, accept_edits, read_only, full_auto. Returns {"decision", "by", "reason"}.
# Independent reference code. Not the source of any product.

import json
import re

MODES = ("default", "accept_edits", "read_only", "full_auto")
# tool name -> (kind, the argument that holds the command or path). Tools not in the table are kind "other".
# rule: allow R6 because this table is only read; apply_mode never writes to `kinds`
DEFAULT_KINDS = {"shell": ("shell", "command"), "bash": ("shell", "command"), "read_file": ("read", "path"),
                 "list_files": ("read", "path"), "write_file": ("edit", "path"), "edit_file": ("edit", "path")}
# Refused in every mode, even when a rule allows them. A command matches an entry when its first word is the
# entry's first word and every other word of the entry appears in it, in any order.
HARD_DENY = ("rm -rf /", "rm -fr /", "rm -rf ~", "rm -fr ~", "rm -rf $HOME", "sudo", "su", "shutdown", "reboot",
             "git push --force", "git push -f", "git reset --hard")
OPEN = "The rules do not settle this call, "
BAD_JSON = ("The arguments are not a valid JSON object, so the call cannot be checked; "
            "send them again as a JSON object.")
READ_ONLY = "The session is in read_only mode, which runs only tools that read, so describe what you would do instead."
RUN_FULL_AUTO = OPEN + "so full_auto mode runs it without asking."
RUN_READ = OPEN + "and reading inside the project runs without asking."
RUN_EDIT = OPEN + "so accept_edits mode runs this edit inside the project without asking."
ASK_READ = "The path is outside the project and no rule covers it, so reading it needs the user's approval."
ASK_EDIT = ("The file is outside the project, and accept_edits mode runs edits only inside it, "
            "so this needs the user's approval.")
ASK_ACCEPT_EDITS = (OPEN + "and accept_edits mode runs only edits inside the project without asking, "
                    "so this needs the user's approval.")
ASK_DEFAULT = OPEN + "so default mode asks the user before it runs."


class ApprovalModesError(Exception):
    pass


def apply_mode(mode, tool_name, arguments, verdict, kinds=None, hard_deny=None, root=""):
    kinds = DEFAULT_KINDS if kinds is None else kinds
    hard_deny = HARD_DENY if hard_deny is None else hard_deny
    # 1. Check the inputs, so a typo in a mode name never quietly means another mode.
    if mode not in MODES:
        raise fail('unknown mode "' + str(mode) + '"; use default, accept_edits, read_only or full_auto')
    if not isinstance(verdict, dict) or verdict.get("decision") not in ("allow", "ask", "deny") \
            or not isinstance(verdict.get("rule"), str) or not isinstance(verdict.get("reason"), str):
        raise fail('the verdict must be a check_permission result, with a decision of "allow", "ask" or "deny"')
    entries = read_hard_deny(hard_deny)
    pair = kinds.get(tool_name, ("other", ""))
    if not isinstance(pair, (list, tuple)) or len(pair) != 2 or not isinstance(pair[1], str) \
            or pair[0] not in ("read", "edit", "shell", "other"):
        raise fail('the kind of "' + tool_name + '" must be [kind, argument], with kind read, edit, shell or other')
    kind, name = pair

    # 2. A deny from the rules is final, because no mode loosens a deny. Then read the arguments.
    if verdict["decision"] == "deny":
        return outcome("refuse", "rules", verdict["reason"])
    try:  # some local models send "" for a tool without arguments
        args = json.loads(arguments if arguments.strip(" \t\r\n") else "{}", parse_constant=int)
    except ValueError:
        args = None
    if not isinstance(args, dict):
        return outcome("refuse", "rules", BAD_JSON)
    value = args.get(name)

    # 3. The hard-deny list applies in every mode and beats any allow rule.
    if kind == "shell" and isinstance(value, str):
        for command in split_command(value):
            present = set(command[1:])
            for entry, words in entries:
                if command[0] == words[0] and all(word in present for word in words[1:]):
                    reason = 'The command matches the hard-deny entry "' + entry + '", which no rule or mode can allow.'
                    return outcome("refuse", "hard_deny", reason)

    # 4. Read-only mode refuses everything that is not a read, whatever the rules allow.
    if mode == "read_only" and kind != "read":
        return outcome("refuse", "mode", READ_ONLY)

    # 5. A rule that decided, or an allow, stands. The mode only settles what the rules left open.
    if verdict["rule"] or verdict["decision"] == "allow":
        return outcome("run" if verdict["decision"] == "allow" else "ask", "rules", verdict["reason"])

    # 6. The mode decides. Full auto runs it, reads inside the project run, accept_edits runs edits inside it.
    inside = isinstance(value, str) and is_inside(value, root)
    if mode == "full_auto":
        return outcome("run", "mode", RUN_FULL_AUTO)
    if kind == "read":
        return outcome("run", "mode", RUN_READ) if inside else outcome("ask", "mode", ASK_READ)
    if mode == "accept_edits" and kind == "edit":
        return outcome("run", "mode", RUN_EDIT) if inside else outcome("ask", "mode", ASK_EDIT)
    return outcome("ask", "mode", ASK_ACCEPT_EDITS if mode == "accept_edits" else ASK_DEFAULT)


def read_hard_deny(hard_deny):
    # Each entry with its words, [(entry, words)]. An entry must be exactly one command.
    if not isinstance(hard_deny, (list, tuple)):
        raise fail("hard_deny must be a list of commands")
    entries = []
    for entry in hard_deny:
        commands = split_command(entry) if isinstance(entry, str) else []
        if len(commands) != 1:
            shown = json.dumps(entry, ensure_ascii=False)
            raise fail('every hard_deny entry must be one command, such as "sudo", not ' + shown)
        entries.append((entry, commands[0]))
    return entries


def outcome(decision, by, reason):
    return {"decision": decision, "by": by, "reason": reason}


def fail(message):
    return ApprovalModesError("apply_mode: " + message)


def split_command(command):
    # Commands as lists of words, cut at ; & | ( ) ` and newlines, with quotes and backslashes dropped
    # (so r'm' reads as rm). Leading NAME=value words are dropped, and "~/" or "/*" read as "~" or "/".
    commands, words, word = [], [], ""
    for c in command + "\n":
        if c in "'\"\\":
            continue
        if c in " \t\r;&|()`\n" and word:
            word = word[:-1] if word.endswith("/*") else word
            words.append(word[:-1] if len(word) > 1 and word.endswith("/") else word)
            word = ""
        if c in ";&|()`\n":
            n = 0
            while n < len(words) and re.match(r"[A-Za-z_][A-Za-z0-9_]*=", words[n]):
                n += 1  # FOO=1 sudo x still runs sudo
            if words[n:]:
                commands.append(words[n:])
            words = []
        elif c not in " \t\r":
            word += c
    return commands


def segments(path):
    # The path's segments after resolving . and .. by text alone. At the top of an absolute path, /.. is /.
    absolute = path.startswith("/")
    stack = []
    for segment in path.split("/"):
        if segment == ".." and stack and stack[-1] != "..":
            stack.pop()
        elif segment not in ("", ".") and (segment != ".." or not absolute):
            stack.append(segment)
    return stack


def is_inside(path, root):
    # A relative path that does not climb out, or an absolute path under an absolute root.
    if not path.strip(" \t\r\n"):
        return False
    stack = segments(path)
    if not path.startswith("/"):
        return not stack or stack[0] != ".."
    top = segments(root)
    return root.startswith("/") and len(top) > 0 and stack[:len(top)] == top
