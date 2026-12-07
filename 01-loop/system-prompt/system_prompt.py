# system_prompt - build an agent's system prompt from its parts, in a fixed order, within a token budget.
#
#   env = {"cwd": "/src/app", "os": "linux", "date": "2026-12-07", "git": "On main, 2 files changed"}
#   rules = [{"path": "AGENTS.md", "text": "Run the tests before you commit."}]
#   out = build_system_prompt("You are a coding assistant.", env, tools, rules, 4000)
#
# Returns {"prompt", "tokens", "trimmed"}. Order: role, tools, instruction files, environment, git status.
# Trimmed first: git status, tools, instruction files (first given first), environment. Never the role.
# Independent reference code. Not the source of any product.

ENV_KEYS = ("cwd", "os", "date", "git")
ENV_LABELS = (("cwd", "Working folder"), ("os", "Operating system"), ("date", "Date"))
MARKER = "\n[... cut to fit the token budget]"
SPACE = " \t\r\n"  # spelled out, so all three languages strip the same characters


class SystemPromptError(Exception):
    pass


def build_system_prompt(role, env, tools, instructions, budget):
    if type(budget) is not int or budget <= 0:
        raise SystemPromptError("system_prompt: budget must be a positive integer")
    if not isinstance(role, str) or not role.strip(SPACE):
        raise SystemPromptError("system_prompt: role must not be empty")

    # 1. Render each section as [rank, heading, body] in prompt order. Rank is trim order.
    sections = render_sections(env or {}, tools or [], instructions or [])

    # 2. Measure in UTF-8 bytes: ceil(bytes / 4) <= budget exactly when bytes <= 4 * budget.
    role = role.strip(SPACE)
    room = 4 * budget
    if size(role) > room:
        raise SystemPromptError("system_prompt: the role alone is %d tokens, over the budget of %d"
                                % ((size(role) + 3) // 4, budget))
    sizes = [size(heading + "\n\n" + body) for _, heading, body in sections]
    total = size(role) + sum(sizes) + 2 * len(sections)  # each section follows a blank line

    # 3. Trim lowest rank first; the part that crosses the limit keeps the whole lines that fit.
    trimmed = []
    for i in sorted(range(len(sections)), key=lambda k: sections[k][0]):
        if total <= room:
            break
        _, heading, body = sections[i]
        body = clip(body, room - (total - sizes[i]) - size(heading + "\n\n") - size(MARKER))
        new_size = size(heading + "\n\n" + body) + 2 if body else 0
        trimmed.append({"part": heading[2:], "action": "clipped" if body else "dropped",
                        "removed_tokens": (sizes[i] + 2 - new_size + 3) // 4})
        total += new_size - sizes[i] - 2
        sections[i][2] = body  # "" when dropped

    # 4. Join what is left, in the fixed order.
    prompt = "\n\n".join([role] + [heading + "\n\n" + body for _, heading, body in sections if body])
    return {"prompt": prompt, "tokens": (size(prompt) + 3) // 4, "trimmed": trimmed}


def render_sections(env, tools, instructions):
    # Checks the parts and renders the non-empty ones; the list order is the prompt order.
    for key, value in env.items():
        if key not in ENV_KEYS:
            raise SystemPromptError("system_prompt: unknown environment fact: " + key)
        if not isinstance(value, str):
            raise SystemPromptError("system_prompt: environment fact " + key + " must be a string")

    sections, lines = [], []
    for i, tool in enumerate(tools):
        function = tool.get("function") or {}
        name = function.get("name")
        if not isinstance(name, str) or not name:
            raise SystemPromptError("system_prompt: tools[%d] has no name" % i)
        description = (function.get("description") or "").strip(SPACE).split("\n")[0]
        lines.append("- " + name + (": " + description if description else ""))
    if lines:
        sections.append([1, "# Tools", "\n".join(lines)])
    for i, item in enumerate(instructions):
        path, text = item.get("path"), item.get("text")
        if not isinstance(path, str) or not path or not isinstance(text, str):
            raise SystemPromptError("system_prompt: instructions[%d] needs a path and a text" % i)
        if text.strip(SPACE):  # an empty file adds nothing
            sections.append([2, "# Instructions from " + path, text.strip(SPACE)])
    facts = [label + ": " + env[key].strip(SPACE) for key, label in ENV_LABELS if env.get(key, "").strip(SPACE)]
    if facts:
        sections.append([3, "# Environment", "\n".join(facts)])
    if env.get("git", "").strip(SPACE):  # last, because it changes most often
        sections.append([0, "# Git status", env["git"].strip(SPACE)])
    return sections


def clip(body, space):
    # The whole lines of body that fit in space bytes, plus MARKER; "" if not one fits.
    # Whole lines only, because half a rule can mean the opposite of the rule.
    used, kept = 0, []
    for line in body.split("\n"):
        used += size(line) + 1  # each line after the first follows a newline
        if used > space + 1:
            break
        kept.append(line)
    text = "\n".join(kept).rstrip(SPACE)
    return text + MARKER if text.strip(SPACE) else ""


def size(text):
    return len(text.encode("utf-8"))
