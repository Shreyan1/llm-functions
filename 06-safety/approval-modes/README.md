# approval-modes

`approval-modes` combines the session's approval mode with a rule verdict for a tool call, deciding to run it, ask the user, or refuse.

Known as: permission modes (Claude Code), approval policy (Codex CLI), approval mode and YOLO mode (Gemini CLI), auto-approve (Cline), plan mode, accept edits.

## What it does

An approval mode is one setting for how much the agent may do without asking, such as only reading while planning, or editing freely in a throwaway container. `approval-modes` takes the mode, one tool call and the verdict `permission-rules` gave for it, and returns run, ask or refuse with a one-sentence reason.

- **Four modes:** `default` asks before anything that changes files or runs a command, `accept_edits` also runs file edits inside the project, `read_only` runs only tools that read, and `full_auto` runs everything the rules leave open.
- **Rules first:** ==A mode only settles what the rules left open.== A deny is refused in every mode, and an ask rule still asks in `full_auto`.
- **A floor:** A short hard-deny list (`sudo`, `rm -rf ~`, `git push --force` and a few more) is refused in every mode.

```
mode      accept_edits
call      edit_file  {"path": "src/app.py"}
verdict   ask, no rule (the default applied)
result    run, by mode, "...runs this edit inside the project without asking."
```

## The problem

Rules say what the user thinks of particular commands and paths. A mode says how much they want to be interrupted right now. Mixing the two causes damage.

- **A mode that overrides rules:** If "full auto" skips every check, the deny rule for `.env` stops working just when nobody is watching.
- **Read-only that is not:** A planning mode that still runs `npm install` is worse than none, because the user believes nothing will change.
- **Edits that wander:** "Accept every edit" also accepts a write to `~/.bashrc` or `../other-repo`.

## Flowchart

The whole function at a glance. Every exit returns a decision and the sentence that explains it.

```flowchart
start: APPLY_MODE(mode, tool call, verdict)
step: Check the mode, the verdict and the hard-deny list
if: Bad mode or verdict? | yes: end: Error
if: The verdict is deny? | yes: end: Refuse, with the rule's reason
if: Arguments not a JSON object? | yes: end: Refuse: send them again as JSON
if: Command on the hard-deny list? | yes: end: Refuse, in every mode
if: Read-only mode and not a read? | yes: end: Refuse: describe it instead
if: A rule decided, or verdict is allow? | yes: end: Run or ask, as the rule says
if: Full auto? | yes: end: Run
if: Read or accept_edits edit, inside? | yes: end: Run
end: Ask the user
```

## Algorithm

The same path in words. Step 1 checks the inputs, steps 2 to 4 are the refusals, and steps 5 and 6 reach the answer.

1. **Check:** Reject an unknown mode, a verdict that is not a `check_permission` result, and malformed `hard_deny` or `kinds` entries, so a typo never quietly means another mode. {lines 1-4}
2. **Deny and read:** A deny is refused with the rule's own reason, since no mode loosens it. Arguments that are not a JSON object are refused with a reason asking the model to resend them. {lines 5-8}
3. **Hard deny:** Each command in a shell line is compared with each hard-deny entry, and a match is refused whatever the mode and the rules say. {lines 9-13}
4. **Read-only:** In `read_only` mode every tool that is not a read is refused, even one an allow rule covers, because the user asked for nothing to change. {line 14}
5. **Rules that decided:** If a rule decided the verdict (its `rule` is not empty), or the verdict is allow, that answer stands, so an ask rule asks in every mode. {lines 15-16}
6. **Mode:** What is left is an ask that no rule settled. `full_auto` runs it, a read inside the project runs, `accept_edits` runs an edit inside the project, and everything else asks. {lines 17-21}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
APPLY_MODE(mode, tool, arguments, verdict, kinds, hard_deny, root)
 1  if mode ∉ {default, accept_edits, read_only, full_auto} then error
 2  if verdict is not an allow, ask or deny verdict then error
 3  entries ← SPLIT(e) for each e in hard_deny      ▷ each must be one command
 4  kind, name ← kinds[tool], or ("other", none)
 5  if verdict.decision = deny then return refuse, verdict.reason
 6  args ← JSON(arguments), reading "" as {}
 7  if args is not an object then return refuse   ▷ "send them again as JSON"
 8  v ← args[name]
 9  if kind = shell and v is text then
10      for each command c in SPLIT(v) do
11          for each entry e in entries do
12              if c[0] = e[0] and every word of e[1..] is in c[1..] then
13                  return refuse, by hard_deny       ▷ in every mode
14  if mode = read_only and kind ≠ read then return refuse, by mode
15  if verdict.rule ≠ "" or verdict.decision = allow then
16      return (run if allow, else ask), verdict.reason
17  inside ← v is text and INSIDE(v, root)
18  if mode = full_auto then return run
19  if kind = read then return run if inside, else ask
20  if mode = accept_edits and kind = edit then return run if inside, else ask
21  return ask
```

The helpers:

- `SPLIT` cuts a command line at `;` `&` `|` brackets, backticks and newlines, drops quotes, backslashes and leading `NAME=value` words, and reads `~/` as `~` and `/*` as `/`.
- `INSIDE` resolves `.` and `..` by text. A relative path is inside unless it climbs out, and an absolute path is inside only under `root`.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Who has the last word, the rules or the mode?** The rules, for anything they decided. A deny is refused in every mode (pseudocode line 5) and an ask rule still asks (pseudocode line 16). The mode only chooses when the verdict came from the default or from parts the rules could not see into. The one exception tightens, because `read_only` refuses even an allowed command.
- **Why does read-only refuse every shell command?** A text check cannot tell that a command only reads, since `git status` reads and `git stash` writes. If your shell runs in a read-only sandbox, give it the kind `read`.
- **Refuse or ask in read-only mode?** Refuse, because a prompt for each edit would turn it back into `default`. The reason tells the model to describe what it would do instead.
- **Why a hard-deny list when deny rules exist?** The user may have written no rules, and in `full_auto` nobody watches. Pass your own list, or an empty one to turn it off.
- **How strict is the hard-deny match?** The first word must match and every other word of the entry must appear, so `git push origin main --force` matches `git push --force`. ==It is a backstop for mistakes, not a security boundary==, because `sh -c` and `rm -r -f /` get past it. Run `full_auto` in a container.
- **Why do reads run without asking?** Reading inside the project changes nothing, and constant prompts train users to approve without looking. Write an ask rule such as `read_file(*.pem)` for files that matter.
- **Who sets the mode?** The user, never the model, so do not give the model a tool that changes it.

## Use it

Ask `permission-rules` first, then pass its verdict here. On refuse, send the reason back as the tool result so the model knows why.

```python
from permission_rules import check_permission   # 06-safety/permission-rules
from approval_modes import apply_mode

RULES = {"allow": ["shell(npm test)"], "ask": ["shell(git push*)"], "deny": ["edit_file(.env)"]}

def gate(call, mode, ask_user):                 # call = one entry of message["tool_calls"]
    name, args = call["function"]["name"], call["function"]["arguments"]
    verdict = check_permission(name, args, RULES, root="/home/me/project")
    result = apply_mode(mode, name, args, verdict, root="/home/me/project")
    if result["decision"] == "ask":
        return ask_user(name, args, result["reason"])
    return result["decision"] == "run"          # if not, send "Not run: " + reason back
```

## Code

The same function in three languages. Each file is complete on its own and gives the same decision and reason for the same call.

{{code}}

## On local models

Small models send malformed calls more often than large hosted ones, and the mode has to hold up when they do.

- **Arguments that are not JSON:** Refused with the same reason `permission-rules` gives, asking for a JSON object. A blank string counts as `{}`.
- **Chained commands:** In `npm test && rm -rf ~/`, every part is checked against the hard-deny list.
- **Paths written in different ways:** `./src//a.py` and `/home/me/project/src/a.py` both count as inside the project.
- **Edits attempted in read-only mode:** The refusal tells the model to describe the change instead, which gives it something useful to do next.

## How it was tested

{{verified}}

## In real tools

Five tools with approval modes, as their public docs describe them. Nothing here is copied from them.

- **Claude Code:** Modes `default`, `acceptEdits`, `plan`, `auto`, `dontAsk` and `bypassPermissions`. Deny rules are documented as blocking in every mode, and `rm -rf ~` as never auto-approved, where this function refuses it. [Permission modes](https://code.claude.com/docs/en/permission-modes)
- **Codex CLI:** Documented as an approval policy (`on-request`, `never`) plus a sandbox mode (`read-only`, `workspace-write`, `danger-full-access`). This function is the approval half only. [Agent approvals and security](https://developers.openai.com/codex/agent-approvals-security)
- **Gemini CLI:** Modes `default`, `auto_edit`, `plan` (read-only) and YOLO, documented as set only from the command line. [Configuration](https://github.com/google-gemini/gemini-cli/blob/main/docs/reference/configuration.md), [policy engine](https://github.com/google-gemini/gemini-cli/blob/main/docs/reference/policy-engine.md)
- **opencode:** No separate mode is documented. Each agent carries its own rules, and the plan agent denies edits outside its plan folder. [Permissions](https://opencode.ai/docs/permissions/)
- **Cline:** Auto-approve switches per category, with the model flagging commands that need approval. YOLO mode is documented as one that "disables all safety checks". [Auto approve](https://docs.cline.bot/features/auto-approve)
