# suggest_rules - read past sessions and suggest allow rules for tool calls the user approved again and again.
#
#   sessions = [{"path": "s1.jsonl", "approved": ["call_1", "call_4"]}, {"path": "s2.jsonl", "approved": ["c7"]}]
#   check = lambda name, args: check_permission(name, args, rules, root=root)   # 06-safety/permission-rules
#   found = suggest_rules(sessions, check, root=root)   # {"suggestions": [...], "withheld": [...], "notes": [...]}
#
# Session files are JSON Lines as written by 04-sessions/session-resume. Nothing is written; the user picks.
# Independent reference code. Not the source of any product.

import json

# tool name -> (the argument a rule's pattern names, its kind), as in permission-rules
# rule: allow R6 because this table is only read
FIELDS = {"shell": ("command", "shell"), "bash": ("command", "shell"), "read_file": ("path", "path"),
          "write_file": ("path", "path"), "edit_file": ("path", "path"), "list_files": ("path", "path")}
# Never suggested: commands that delete, change permissions, run other code, reach the network or rewrite history.
NEVER = ("rm", "rmdir", "shred", "dd", "mkfs", "truncate", "chmod", "chown", "chgrp", "sudo", "su", "doas",
         "kill", "killall", "pkill", "shutdown", "reboot", "sh", "bash", "zsh", "fish", "eval", "exec", "source",
         "env", "xargs", "nohup", "timeout", "nice", "command", "find", "npx", "python", "python3", "node",
         "ruby", "perl", "php", "curl", "wget", "ssh", "scp", "rsync", "nc", "git push", "git reset",
         "git clean", "git checkout", "git restore", "git rebase", "npm publish", "cargo publish")
OPERATORS = ";&|<>$`(){}\\\n\r"
# Path segments that look like secrets, keys or git internals: exact names, then endings, then words inside.
SENSITIVE = (".git", ".ssh", ".aws", ".gnupg", ".netrc", ".npmrc", ".pypirc", "id_rsa", "id_ed25519")
SENSITIVE_ENDS = (".pem", ".key", ".p12", ".pfx")
SENSITIVE_WORDS = ("secret", "credential", "password")
PLAIN = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._+-"
SUBCOMMAND = "abcdefghijklmnopqrstuvwxyz0123456789-_:"
SECRET_END = "which looks like a secret, a key or git internals."
BARE = "This tool has no argument a rule can name, so the only rule would be its bare name, which allows every call."
CHAINED = "The command chains, pipes, redirects or uses variables, so a prefix rule cannot describe it safely."
UNUSUAL = "It starts with a path, an assignment or unusual characters, so no safe pattern can be made from it."
OUTSIDE = "The path is outside the project, and rules are only suggested for paths inside it."


class SuggestRulesError(Exception):
    pass


def suggest_rules(sessions, check, root="", min_count=3, min_sessions=2, max_sessions=50, max_bytes=2000000):
    # 1. Check the arguments.
    if min(min_count, min_sessions, max_sessions, max_bytes) < 1:
        raise fail("min_count, min_sessions, max_sessions and max_bytes must all be at least 1")
    if not isinstance(sessions, list):
        raise fail(SHAPE)
    groups, notes = {}, []
    if len(sessions) > max_sessions:
        notes.append("Read only the first %d of %d sessions." % (max_sessions, len(sessions)))
    for s, entry in enumerate(sessions[:max_sessions]):
        ok = isinstance(entry, dict) and isinstance(entry.get("path"), str) and isinstance(entry.get("approved"), list)
        if not ok or not all(isinstance(i, str) for i in entry["approved"]):
            raise fail(SHAPE)
        calls = read_calls(entry["path"], max_bytes, notes)
        # 4. Each approved call, once: generalise it, skip it if a rule already allows it, count it in its group.
        for call_id in dict.fromkeys(entry["approved"]):
            function = calls.get(call_id)
            if not isinstance(function, dict) or not isinstance(function.get("name"), str):
                continue
            name, arguments = function["name"], function.get("arguments")
            found = generalise(name, arguments, root) if isinstance(arguments, str) else None
            if found is None:
                continue
            subject, example, reason = found
            decision = check(name, arguments).get("decision")
            if decision == "allow":
                continue  # already covered: this call would not ask again
            if decision == "deny":
                reason = 'Your current rules deny "' + example + '", so a rule for this group is not suggested.'
            new = {"count": 0, "sessions": 0, "last": -1, "example": example, "reason": ""}
            group = groups.setdefault(subject, new)
            group["count"] += 1
            group["sessions"] += group["last"] != s
            group["last"] = s
            group["reason"] = group["reason"] or reason  # one risky call withholds the whole group

    # 5. Keep groups above both thresholds, most approvals first; split into suggestions and withheld.
    kept = [(k, g) for k, g in groups.items() if g["count"] >= min_count and g["sessions"] >= min_sessions]
    kept.sort(key=lambda kg: (-kg[1]["count"], -kg[1]["sessions"]))
    suggestions = [{"rule": k, "count": g["count"], "sessions": g["sessions"], "example": g["example"]}
                   for k, g in kept if not g["reason"]]
    withheld = [{"subject": k, "count": g["count"], "sessions": g["sessions"], "example": g["example"],
                 "reason": g["reason"]} for k, g in kept if g["reason"]]
    return {"suggestions": suggestions, "withheld": withheld, "notes": notes}


SHAPE = 'sessions must be a list of {"path": text, "approved": [call ids as text]}'


def fail(message):
    return SuggestRulesError("suggest_rules: " + message)


def read_calls(path, max_bytes, notes):
    # 2. Read the start of the file, up to max_bytes; a cut last line is dropped.
    try:
        with open(path, "rb") as f:
            data = f.read(max_bytes + 1)
    except OSError:
        raise fail("cannot read the session file " + path) from None
    if len(data) > max_bytes:
        data = data[:data.rfind(b"\n", 0, max_bytes) + 1]
        notes.append("Read only the start of %s, because it is larger than %d bytes." % (path, max_bytes))
    # 3. Every tool call the session made, by id. Lines that are not message records are skipped.
    calls = {}
    for line in data.decode("utf-8", errors="replace").split("\n"):
        try:
            record = json.loads(line)
        except ValueError:
            continue
        message = record.get("message") if isinstance(record, dict) and record.get("type") == "message" else None
        if isinstance(message, dict) and message.get("role") == "assistant":
            for call in message.get("tool_calls") or []:
                if isinstance(call, dict) and isinstance(call.get("id"), str):
                    calls.setdefault(call["id"], call.get("function"))
    return calls


def clip(text):
    return text[:120] + "..." if len(text) > 120 else text


def generalise(name, arguments, root):
    # One call -> (subject, example, reason); reason "" means the subject is a rule worth suggesting.
    try:
        args = json.loads(arguments) if arguments.strip(" \t\r\n") else {}
    except ValueError:
        return None
    if name not in FIELDS:
        return (name, clip(arguments), BARE) if isinstance(args, dict) else None
    field, kind = FIELDS[name]
    value = args.get(field) if isinstance(args, dict) else None
    if not isinstance(value, str) or not value.strip(" \t\r\n"):
        return None
    example = clip(value)
    if kind == "shell":
        words = [w for w in value.replace("\t", " ").split(" ") if w]
        head = name + "(" + words[0].split("=")[0] + ("=" if "=" in words[0] else "") + " ...)"  # never a value
        if any(c in OPERATORS for c in value):
            return (head, example, CHAINED)
        program = words[0][2:] if words[0].startswith("./") else words[0]
        if not program or program[0] in "._+-" or any(c not in PLAIN for c in program):
            return (head, example, UNUSUAL)
        # The program, its subcommand if it has one, and the script name after `run`.
        prefix = words[:1]
        if len(words) > 1 and is_subcommand(words[1]):
            prefix = words[:3] if words[1] == "run" and len(words) > 2 and is_subcommand(words[2]) else words[:2]
        return (name + "(" + " ".join(prefix) + "*)", example, risky(prefix))
    path = normalise_path(value, root)
    if path == ".." or path.startswith(("/", "../")):
        return (name + "(outside the project)", example, OUTSIDE)
    segments = path.split("/")
    if any(c not in PLAIN for c in segments[0]):
        return (name + "(" + segments[0] + " ...)", example, UNUSUAL)
    rule = name + "(" + (segments[0] + "/**" if len(segments) > 1 else path) + ")"
    for seg in segments:
        low = seg.lower()
        if low in SENSITIVE or low.startswith(".env") or low.endswith(SENSITIVE_ENDS) \
                or any(word in low for word in SENSITIVE_WORDS):
            return (rule, example, 'A rule for this would also allow "' + clip(path) + '", ' + SECRET_END)
    return (rule, example, "")


def is_subcommand(word):
    return len(word) <= 24 and "a" <= word[0] <= "z" and all(c in SUBCOMMAND for c in word)


def risky(prefix):
    # The rule "prefix*" is risky if it would match a NEVER command, or if any of its words starts one.
    text = " ".join(prefix)
    for never in NEVER:
        tails = (" ".join(prefix[i:]) for i in range(len(prefix)))
        if never.startswith(text) or any(t == never or t.startswith(never + " ") for t in tails):
            return ('A rule for this would also allow "' + never + '", which is on the never-suggest list of '
                    "commands that delete, change permissions, run other code, reach the network or rewrite history.")
    return ""


def clean_path(path):
    # Resolve . and .. by text alone, as permission-rules does.
    absolute = path.startswith("/")
    stack = []
    for segment in path.split("/"):
        if segment == ".." and stack and stack[-1] != "..":
            stack.pop()
        elif segment not in ("", ".") and (segment != ".." or not absolute):
            stack.append(segment)
    return ("/" if absolute else "") + "/".join(stack) or "."


def normalise_path(path, root):
    # Clean the path, then make a path inside `root` relative to it.
    result = clean_path(path)
    if root and result.startswith("/"):
        prefix = clean_path(root).rstrip("/") + "/"
        if (result + "/").startswith(prefix):
            return result[len(prefix):] or "."
    return result
