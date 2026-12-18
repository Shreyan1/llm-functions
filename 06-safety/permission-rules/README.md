# permission-rules

`permission-rules` checks an agent's tool call against allow, ask and deny rules before it runs, returning allow, ask the user, or deny.

Known as: `/permissions` (Claude Code), policy engine (Gemini CLI), execpolicy (Codex CLI), allow and deny rules.

## What it does

An agent should not run everything without asking, nor ask about everything. `permission-rules` sits between the model's tool call and the code that runs it, and decides which.

It takes one tool call (name and raw `arguments` string) and three rule lists, and returns a decision, the rule that decided, and a reason. A rule is a tool name (`read_file`), covering every call of that tool, or `tool(pattern)` (`shell(git status*)`, `edit_file(src/**)`), covering calls whose command or path matches. No model calls, no file access. For example:

```
rules   allow: shell(git status*)    deny: shell(rm *)
call    shell  {"command": "git status && rm -rf ~"}
result  deny, rule "shell(rm *)", for the command "rm -rf ~"
```

## The problem

The obvious check compares the text the model sent with each rule. That is easy to get past, often by accident:

- **Commands joined together:** A prefix check for `git status*` passes `git status && rm -rf ~`, because the text does start with `git status`.
- **Quotes and escapes:** A deny rule for `rm*` misses `r'm' x`, which the shell still runs as `rm`.
- **Paths that climb out:** `edit_file(src/**)` matched as plain text also passes `src/../../etc/passwd`.

This function splits commands as the shell would, and resolves `..` in paths, before matching. Even so, ==matching shell text is a convenience, not a security boundary==, because `sh -c`, `eval` and `xargs` run commands no rule sees. Use a sandbox too.

## Flowchart

The whole function at a glance. Bad rules raise an error; bad arguments are denied.

```flowchart
start: CHECK_PERMISSION(tool, arguments, rules)
step: Parse every rule in the three lists
if: A malformed rule? | yes: end: Error
if: Arguments not a JSON object? | yes: end: Deny: send them again as JSON
step: Split the command into commands, or normalise the path
if: Nothing usable to check? | yes: end: Deny: no usable argument
loop:
if: More commands to check? | no: exit
step: Keep its strictest matching rule, or the default
again:
if: Allowed, but hidden parts or an outside path? | yes: end: Ask
end: Return the strictest answer and its reason
```

## Algorithm

The same path in words. Steps 1 and 2 check the inputs, step 3 decides what is being checked, and steps 4 and 5 reach the answer.

1. **Parse:** Parse every rule in all three lists, even rules for other tools. A malformed rule is an error, because a rule that silently never matches is worse than none. {lines 1-3}
2. **Read:** Parse the arguments as a JSON object, treating a blank string as `{}`. Anything else is denied with a reason asking for JSON, since the call could not run anyway. {lines 4-5}
3. **Subjects:** A shell command is split into separate commands, with quotes and leading `NAME=value` assignments removed; a path is normalised. A tool with no designated argument gets one empty subject, which only bare rules can match. A missing or unusable argument is denied. {lines 6-11}
4. **Match:** For each subject, one pass over the rules keeps the strictest one that matches; if none does, the default applies. It also notes whether any matching rule named a path, for step 5. {lines 12-19}
5. **Combine:** The strictest subject decides the call. If the answer would be allow but the command contained something the rules cannot see into, it becomes ask. So does a path outside the project that only a bare rule or the default allowed, because those were written with the project in mind. {lines 20-23}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
CHECK_PERMISSION(tool, arguments, rules, default, fields, root)
 1  for each list in allow, ask, deny do
 2      for each r in rules[list] do
 3          parsed ← parsed + [(list, PARSE(r))]  ▷ a malformed rule is an error
 4  args ← JSON(arguments), reading "" as {}
 5  if args is not an object then return deny     ▷ "send them again as JSON"
 6  name, kind ← fields[tool]; v ← args[name]
 7  if kind = "shell" and v is text then subjects, hidden ← SPLIT(v)
 8  else if tool is in fields then
 9      subjects ← [NORMALISE(v, root)] if v is non-blank text, else []
10  else subjects ← [""]                          ▷ only bare rules can match
11  if subjects is empty then return deny         ▷ no usable argument
12  for each s in subjects do
13      found, named ← none, false
14      for each (list, rule) in parsed do        ▷ one pass over the rules
15          if rule.tool = tool and MATCH(rule.pattern, s, kind) then
16              named ← named or rule has a pattern
17              if found = none or list stricter than found then found ← (list, rule)
18      d ← found.list if found ≠ none, else default
19      if kind = "path" and s is outside the root and not named then hidden ← outside
20      worst ← the strictest (d, found, s) so far  ▷ deny > ask > allow
21  if worst.d = allow and hidden ≠ none then
22      return ask              ▷ > file, NAME=value, $( ), unclosed quote, outside path
23  return worst with its reason
```

The helpers:

- `SPLIT` cuts at `&&` `||` `;` `|` `&`, newlines and brackets, takes `$( )` contents out as commands of their own, and removes quotes, escaping backslashes and leading `NAME=value`.
- `MATCH` covers the whole text, and a bare rule (no pattern) matches every subject. In paths `*` stops at `/` and `**` does not; in commands both match anything.
- For paths, a relative pattern never matches a path outside the root, meaning one that is `..` or starts with `/` or `../` once the root is removed. Without a `root`, every absolute path counts as outside.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Which rule wins?** ==Deny beats ask beats allow==, whatever the order or how specific the pattern is (pseudocode line 17). No allow rule can undo a deny.
- **What if no rule matches?** The default applies, which is `"ask"` unless you pass `"allow"` or `"deny"`.
- **What about compound commands?** Every part must be allowed for the call to be allowed. One denied part denies the call; otherwise any part that needs asking makes the call ask.
- **Is a deny list enough?** No, a shell deny list cannot be complete. Wrappers (`timeout 5 rm`), `sh -c` and interpreters get past it. Use default `"ask"` with an allow list.
- **What about parts the rules cannot see?** A redirect with `<` or `>`, `$( )`, `<( )`, backticks, leading `NAME=value`, or an unclosed quote or bracket makes the call at most ask, even when every visible part is allowed or the default is allow (pseudocode line 21). A deny or ask is returned as it is, so a denied command inside `$( )` is still denied. `2>&1` only copies a descriptor, so it does not count.
- **Does a star after a space match the bare command?** No, the space is literal, so `npm test *` misses bare `npm test`.
- **How do path patterns match?** `edit_file(.env)` matches `.env` at any depth inside the root, as in `.gitignore`; a pattern with `/` is anchored at the root. A relative pattern never matches a path outside the root, so there only bare rules and patterns starting with `/` or `../` apply.
- **Can a bare rule allow a path outside the project?** No. `allow: edit_file` was written with the project in mind, so for a path outside the root the answer is at most ask (pseudocode line 19). Only a rule that names the outside path, such as `read_file(/tmp/**)`, can allow it. This matters with a deny like `edit_file(.env)`, because it only covers the project, so without this `/etc/.env` would be allowed. Without a `root`, every absolute path is outside, so pass one.
- **What about symlinks?** The function never reads the file system. Call it with the path as given and with the resolved path, and take the stricter answer.
- **Why so much code?** The shell splitter is most of it.

## Use it

Call it before running each tool call. On deny, send the reason back as the tool result so the model knows why.

```python
from permission_rules import check_permission

RULES = {"allow": ["read_file", "shell(git status*)"], "ask": ["edit_file"], "deny": ["shell(rm *)"]}

def run_call(call, run_tool, ask_user):       # call = one entry of message["tool_calls"]
    fn = call["function"]
    v = check_permission(fn["name"], fn["arguments"], RULES, root="/home/me/project")
    if v["decision"] == "ask" and ask_user(fn["name"], fn["arguments"], v["reason"]):
        v["decision"] = "allow"
    if v["decision"] != "allow":
        return "Not run: " + v["reason"]       # becomes the tool result the model reads
    return run_tool(fn["name"], fn["arguments"])
```

## Code

The same function in three languages. Each file is complete on its own and gives the same decision and reason for the same call.

{{code}}

## On local models

Small models send malformed tool calls more often than large hosted ones. These are the cases this function was written around.

- **Arguments that are not JSON:** Small models drop a brace or wrap JSON in prose. The call is denied with a reason asking for a JSON object, which is usually fixed next turn.
- **`""` instead of `{}`:** Treated as `{}`.
- **Wrong argument name** (`cmd` for `command`): Denied, and the reason names the argument expected.
- **Chained commands** (`cd x && npm test`): Each part is checked, so one rule per command is enough.
- **`2>&1` on every command:** It does not force a question.

## How it was tested

{{verified}}

## In real tools

Three tools that solve the same problem, and what each does differently. Nothing here is copied from them.

- **Claude Code:** Documented as checking deny, then ask, then allow; it splits compound commands; deny matches past a leading assignment; file rules use gitignore syntax; with symlinks, deny applies if either path matches. [Configure permissions](https://code.claude.com/docs/en/permissions)
- **Gemini CLI:** Asks on redirection and command substitution even when a rule matches, unless the rule opts in. [Policy engine](https://github.com/google-gemini/gemini-cli/blob/main/docs/reference/policy-engine.md)
- **Codex CLI:** Token-prefix rules (allow, prompt, forbidden); the strictest match wins. [execpolicy README](https://github.com/openai/codex/blob/main/codex-rs/execpolicy/README.md)
