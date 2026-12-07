# suggest-rules

`suggest-rules` reads past agent sessions and proposes allow rules for the tool calls a user approved by hand again and again.

Known as: `/fewer-permission-prompts` and "don't ask again" (Claude Code), `prefix_rule` (Codex CLI), "Allow always" (opencode), "Allow for all future sessions" (Gemini CLI).

## What it does

An agent that asks before every command soon asks about the same harmless ones many times a day. `suggest-rules` finds the calls the user approved in saved sessions, groups them into patterns such as `npm test` or everything under `src/`, and proposes a rule for each pattern approved often enough. ==It never writes settings==, so the user picks.

- **Input:** Session files in the `session-resume` format, each with the ids of the calls the user approved by hand, and a `check` function that answers with the user's current rules.
- **Output:** Suggestions, most approved first, each with its count, sessions and an example call, plus the patterns held back and why.

```
approved   npm test (x3), npm test -- --watch, git status (x3), rm -rf build (x4)
suggests   shell(npm test*)   4 calls in 3 sessions
           shell(git status*) 3 calls in 3 sessions
withholds  shell(rm*)         "a rule for this would also allow rm"
```

## The problem

Approval prompts protect the user only while the user still reads them. Two things go wrong when they come too often:

- **Prompt fatigue:** After the twentieth `git status`, people approve without looking, and the one prompt that mattered gets the same reflex.
- **Hasty rules:** A user writing an allow list in a hurry writes `shell(git*)`, which also allows `git push --force`, or a bare `shell`, which allows everything.

Suggesting rules from what was really approved, and refusing the risky ones, reduces the prompts without widening what runs unchecked.

## Flowchart

The whole function at a glance. The loop runs once for each approved call in each session.

```flowchart
start: SUGGEST-RULES(sessions, check)
if: A limit below 1? | yes: end: Error
step: Read each session file, up to the size and count caps
loop:
if: More approved calls? | no: exit
step: Turn the call into a pattern, or a reason not to
if: Existing rules already allow it? | yes: step: Skip it | again
if: Existing rules deny it? | yes: step: Mark the group as withheld
step: Count it in its group, once per session
again:
step: Keep groups above both thresholds
end: Return suggestions and withheld, most approved first
```

## Algorithm

The same path in words. Steps 1 and 2 read the history, steps 3 to 5 sort the approved calls into groups, and step 6 picks.

1. **Check:** Every limit must be at least 1, and every session must name a file and list approved call ids, because a wrong value would give a silently wrong answer. {lines 1, 3}
2. **Read:** Take at most `max_sessions` sessions and at most `max_bytes` from each file, because old transcripts can be very large. Collect each tool call by its id. {lines 2-5}
3. **Generalise:** A shell command becomes its program and subcommand, such as `shell(npm test*)`, and a path its top folder, such as `read_file(src/**)`. Anything that cannot be described safely gets a reason instead. {lines 7-8, 17-30}
4. **Ask the current rules:** A call the rules already allow would not prompt again, so it is skipped. A call they deny marks its whole group as withheld. {lines 9-11}
5. **Count:** Add the call to its group and count each session once. The first reason seen sticks, so ==one risky call withholds the whole group==. {lines 12-13}
6. **Pick:** Keep groups with at least `min_count` calls in at least `min_sessions` sessions, most approved first, split into suggestions and withheld. {lines 14-16}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
SUGGEST-RULES(sessions, check, root, limits)
 1  if limits.min_count, min_sessions, max_sessions or max_bytes < 1 then error
 2  for each s in the first max_sessions of sessions do
 3      if s is not {path, approved ids} or s.path cannot be read then error
 4      data ← first max_bytes of the file at s.path    ▷ a cut last line is dropped
 5      calls ← call id → call, for every tool call in a message record of data
 6      for each id in s.approved, once each, that is in calls do
 7          (subject, example, reason) ← GENERALISE(calls[id], root)
 8          if there is no subject then continue        ▷ unusable arguments
 9          verdict ← check(calls[id].name, calls[id].arguments)
10          if verdict = "allow" then continue          ▷ already covered
11          if verdict = "deny" then reason ← DENIED(example)
12          g ← groups[subject], new if missing; g.count ← g.count + 1
13          count s once in g.sessions; if g.reason is empty then g.reason ← reason
14  kept ← groups with count ≥ min_count and sessions ≥ min_sessions
15  sort kept by count, then sessions, largest first; ties keep first-seen order
16  return kept without a reason as suggestions, kept with one as withheld, notes

GENERALISE(call, root)
17  if call.name is not a shell or path tool then return (call.name, BARE)
18  v ← the command or path argument; if missing or blank then return nothing
19  if call.name runs shell commands then
20      if v has any of ; & | < > $ ` ( ) { } \ or a line break then return CHAINED
21      w ← v split on spaces and tabs
22      if w[0] is not a plain program name then return UNUSUAL
23      p ← w[0], then w[1] if it looks like a subcommand,
24          then w[2] too if w[1] = "run" and w[2] looks like a subcommand
25      return (name(p*), RISKY(p))                 ▷ "" when p is not risky
26  v ← NORMALISE(v, root)
27  if v is outside the project then return OUTSIDE
28  if the top folder of v has unusual characters then return UNUSUAL
29  if a segment of v looks like a secret, a key or .git then return SENSITIVE(v)
30  return (name(top folder of v + "/**", or v itself at the top), "")
```

`RISKY(p)` (pseudocode line 25) compares the rule `p*` with a never-suggest list of about fifty commands such as `rm`, `sudo`, `curl`, `python` and `git push`. It refuses `git*` because that matches `git push`, and `time rm*` because a later word starts an entry.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Suggest, or write the settings?** Suggest. A rule changes what runs without a question, so the person who lives with it should read it first.
- **How much of a command goes into the rule?** The program and one subcommand, plus the script name after `run`, because `npm run*` would allow every script in the project. A second word counts as a subcommand only if it is short, lower case and has no `.` or `/`, so ==paths, URLs and secrets never enter a rule==.
- **Why `npm test*` and not `npm test *`?** In `permission-rules` a space before the star is literal, so `npm test *` would not match plain `npm test`. The cost is that `ls*` also matches `lsof`, which is why the never-suggest check is run against the widened pattern.
- **What about chains such as `cd app && npm test`?** Withheld, because anything with redirection, pipes, `$` or `;` can hide a second command. Claude Code documents saving one rule per part instead.
- **Why ask the user's rules through `check`?** The matching already lives in `permission-rules`, and a copy would drift apart from it.
- **Why two thresholds?** Many approvals in one session can be one long task, while approvals across sessions show a habit, which is what a lasting rule is for.

## Use it

Record the id of every call the user approved at a prompt, next to the session file, then run this now and then and show the result.

```python
from permission_rules import check_permission   # 06-safety/permission-rules
from suggest_rules import suggest_rules

RULES = {"allow": ["shell(git status*)"], "deny": ["edit_file(.env)"]}
root = "/home/me/project"
sessions = [{"path": "s1.jsonl", "approved": ["call_3", "call_9"]},
            {"path": "s2.jsonl", "approved": ["call_2"]}]
found = suggest_rules(sessions, lambda n, a: check_permission(n, a, RULES, root=root), root=root)
for s in found["suggestions"]:
    print(s["rule"], s["count"], "calls in", s["sessions"], "sessions, e.g.", s["example"])
```

## Code

The same function in three languages. Each file is complete on its own, so copy one, pass in your sessions and your `check`, and call it.

{{code}}

## On local models

Small models write tool calls in ways that would split or spoil the counts. These cases are handled.

- **Arguments that are not JSON:** A call whose arguments cannot be read is skipped (pseudocode line 8), because there is no pattern to learn from it.
- **Doubled spaces and tabs:** `make  test` and `make\ttest` both count as `make test` (pseudocode line 21).
- **`2>&1` on every command:** Small models add it often. It counts as redirection, so those calls are withheld and only the plain command earns a suggestion.
- **Absolute paths:** A path written in full inside the project is made relative to `root` first, so it lands in the same group as the short form (pseudocode line 26).
- **Short call ids:** Ids such as `call_1` are only unique inside one session, so each is looked up in its own file only.

## How it was tested

{{verified}}

## In real tools

Five tools that turn approvals into rules, as their public docs describe them. Nothing here is copied from them.

- **Claude Code:** "Don't ask again" for a Bash command is documented as saving a rule per repository and command, one per part of a compound command. The `/fewer-permission-prompts` skill is documented as scanning transcripts for common read-only Bash and MCP calls and adding an allowlist to `.claude/settings.json`. [Permissions](https://code.claude.com/docs/en/permissions), [commands](https://code.claude.com/docs/en/commands)
- **Codex CLI:** Rules are documented as `prefix_rule` token lists such as `["gh", "pr", "view"]`, which Codex may suggest during an approval. [Rules](https://developers.openai.com/codex/rules)
- **Gemini CLI:** "Allow for all future sessions" is documented as an opt-in that saves a policy rule; `commandPrefix` matches commands starting with the given text. [Policy engine](https://geminicli.com/docs/reference/policy-engine/)
- **opencode:** "Allow always" is documented as saving proposed patterns such as `git status *` as project rules that never override a deny. [Permissions](https://opencode.ai/docs/permissions)
- **Cline:** Auto-approve is documented as switches per category, with the model's `requires_approval` flag marking commands that need approval. [Auto approve](https://docs.cline.bot/features/auto-approve)
