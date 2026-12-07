# plan-mode

`plan-mode` keeps an agent to read-only tools until the user approves its plan, then restores every tool with the approved plan in the conversation.

Known as: plan mode and `ExitPlanMode` (Claude Code), `/plan` (Codex CLI), plan agent (opencode), plan mode and `exit_plan_mode` (Gemini CLI), Plan and Act (Cline).

## What it does

Plan mode splits an agent's work in two. First the model researches with tools that only read and writes a plan. Then the user approves the plan or says what to change, and only after approval may the model edit files or run commands.

`plan-mode` runs this as a small state machine with three states, `planning`, `review` and `normal`. You keep the state between turns and pass in each event, either a tool call from the model or the user's answer to a plan. It returns the new state, ==the tools list for the next request==, an action for you, and the tool result to send back when there is one. No model is called. For example:

```
planning  tools: read_file, grep, present_plan
model     edit_file {...}               reply  Plan mode is on, so "edit_file" was not run...
model     present_plan {"plan": "..."}  ask    show the plan to the user
user      approves                      reply  The user approved your plan... Approved plan: ...
normal    tools: read_file, edit_file, grep, run_shell
```

## The problem

A prompt that says "plan first" is not enough, and small models break it most often.

- **The instruction is ignored:** A model that sees `edit_file` in its tools list will often call it anyway, because the task seems clear to it.
- **There is no clean hand-over:** The plan ends up somewhere in a long reply, and the user's "yes" arrives as a new message that the model may read as a new task.
- **The approved plan gets lost:** If approval only flips a switch in your code, the model is never told what was agreed, and it drifts.

## Flowchart

The whole function at a glance. Mistakes by the caller raise an error, and mistakes by the model come back as a tool result.

```flowchart
start: PLAN_MODE(state, tools, read_only, call or answer)
step: Check the state, the tools and the read-only list
if: Anything wrong? | yes: end: Error
if: The user answered a plan? | yes: step: Approve to normal mode, or reject back to planning
if: The model called present_plan? | yes: step: A usable plan goes to review, else say why not
if: Any other tool call? | yes: step: Run it if allowed in this mode, else refuse it
step: Write the tool result, if there is one
end: Return the state, its tools list and the action
```

## Algorithm

The same path in words. Step 1 checks the inputs, steps 2 to 4 handle the event, and step 5 builds what you send next.

1. **Check:** Reject a bad state, a call and an answer together, repeated tool names, and `read_only` names that are not tools. Each would quietly give the model the wrong tools. {lines 1-4}
2. **Answer:** An answer is only valid while a plan is in review. Approval moves to `normal` and rejection back to `planning`, and the answer becomes the tool result of the waiting `present_plan` call. {lines 5-9}
3. **Present:** In `planning`, a usable plan moves the state to `review` with the action `ask`, so you show it to the user. An unusable one gets a tool result saying what was wrong. {lines 10-18}
4. **Run or refuse:** Any other call runs if plan mode is off or the tool is read-only. Otherwise it is refused with a tool result naming the tools the model may use. {lines 19-20}
5. **Return:** Wrap any text as a tool message for the right call, and return every tool in `normal`, or the read-only tools plus `present_plan`. {lines 21-24}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
PLAN_MODE(state, tools, read_only, call, approve, feedback, max_plan_chars)
 1  if max_plan_chars < 1, or call and approve are both given, then error
 2  mode, plan, id ← state.mode, state.plan, state.call_id
 3  if mode ∉ {planning, review, normal} or (mode = review and id = "") then error
 4  usable ← CHECK_TOOLS(tools, read_only)         ▷ read-only tools, in tools order
 5  action, content, reply_to ← "none", none, call.id
 6  if approve ≠ none then                          ▷ the user's answer to the plan
 7      if mode ≠ review then error
 8      mode, reply_to ← (normal if approve, else planning), id
 9      content ← APPROVED + plan + notes if approve, else REJECTED + feedback
10  else if call ≠ none then
11      name ← call.function.name
12      if lower(name) is present_plan or an alias then
13          if mode = normal then content ← PLAN_OFF
14          else if mode = review then content ← WAITING   ▷ the first plan stands
15          else
16              text, problem ← READ_PLAN(call.function.arguments, max_plan_chars)
17              if problem ≠ none then content ← problem
18              else mode, plan, id, action ← review, text, call.id, "ask"
19      else if mode = normal or name ∈ read_only then action ← "run"
20      else content ← REFUSED(name, usable)        ▷ names the tools it may use
21  if content ≠ none then
22      action, message ← "reply", tool message for reply_to with content
23  next ← tools if mode = normal, else usable + [PRESENT_PLAN_DEFINITION]
24  return (mode, plan, id if mode = review else ""), next, action, message
```

```pseudocode
READ_PLAN(arguments, max_plan_chars)
1  args ← JSON(arguments), reading "" as {}
2  if args is not an object then return BAD_PLAN  ▷ shows the expected format
3  v ← the first of args.plan, args.steps, args.content, args.text that is present
4  if v is a list of strings then v ← its items joined with new lines
5  text ← v with spaces and new lines trimmed from both ends if v is text, else ""
6  if text = "" then return BAD_PLAN
7  if length(text) > max_plan_chars then return LONG_PLAN
8  return text
```

`CHECK_TOOLS` also refuses a tool named like the plan tool, such as `exit_plan_mode`.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Hide the other tools, or refuse their calls?** Both. A model calls what it sees, so the plan-mode list holds only the read-only tools and `present_plan`. A model may still call a tool it saw earlier, so that call is refused too (pseudocode line 20). Each change of list costs a prompt cache miss, which is cheap next to an unwanted edit.
- **Who decides what is read-only?** The caller, by name, because the function cannot tell what a tool does. ==Do not list a shell tool as read-only== unless you check each command too, for example with `permission-rules`.
- **How does the answer reach the model?** As the tool result of its `present_plan` call, so no call is left unanswered and no extra user message is needed.
- **Why repeat the plan on approval?** Small models read tool arguments less carefully than text, so the tool result holds the exact plan the user agreed to, plus any notes.
- **Where does the plan live?** In the returned state, not in a file as in Gemini CLI and opencode.
- **Clear the conversation on approval?** No, because the research is often what the plan needs. To start fresh, as Codex CLI offers, open a new conversation with `state["plan"]`.

## Use it

Send `pm["tools"]` with every request, and pass each tool call through `plan_mode` before you run it.

```python
from plan_mode import plan_mode

READ_ONLY = ["read_file", "grep", "list_dir"]
pm = plan_mode({"mode": "planning"}, TOOLS, READ_ONLY)   # each request: llm(messages, pm["tools"])

def handle(call):                                        # call = one entry of message["tool_calls"]
    global pm
    pm = plan_mode(pm["state"], TOOLS, READ_ONLY, call=call)
    if pm["action"] == "ask":                            # show the plan, wait for the user
        ok, notes = ask_user(pm["state"]["plan"])
        pm = plan_mode(pm["state"], TOOLS, READ_ONLY, approve=ok, feedback=notes)
    return pm["message"] or run_tool(call)               # the tool message to append
```

## Code

The same function in three languages. Each file is complete on its own and gives the same state, tools and text for the same event.

{{code}}

## On local models

Small models drift from a protocol more than large hosted ones. These are the slips this function handles.

- **Calling an edit tool anyway:** Refused, with the tools it may use and a reminder to present a plan.
- **The plan tool under another name:** Names such as `exit_plan_mode` and `ExitPlanMode` are read as `present_plan`, ignoring case.
- **The plan in the wrong shape:** A list of steps is joined with new lines, and a plan under `steps`, `content` or `text` is accepted.
- **No plan in the call:** Often the plan went into the reply text instead. The tool result shows an example call.
- **Calling `present_plan` after approval:** The model is told plan mode is off.
- **A plan that runs on:** Plans over `max_plan_chars` (8,000 by default) are refused with a request to shorten them.

## How it was tested

{{verified}}

## In real tools

Five tools that solve the same problem, and what each is documented as doing. Nothing here is copied from them.

- **Claude Code:** Documented as reading files and running shell commands to explore, without editing source, until you approve. `ExitPlanMode` presents the plan, and the options choose the next permission mode or keep planning. [Permission modes](https://code.claude.com/docs/en/permission-modes), [Tools reference](https://code.claude.com/docs/en/tools-reference)
- **Codex CLI:** `/plan` is documented as switching the chat into plan mode, and "Yes, clear context and implement" as starting a fresh chat that holds the complete plan. [Slash commands](https://learn.chatgpt.com/docs/developer-commands?surface=cli)
- **opencode:** The `plan` agent is documented as unable to edit files except its own plan files, with shell commands left to your permission settings. Tab switches to `build`. [Agents](https://opencode.ai/v1/docs/agents/)
- **Gemini CLI:** Documented as allowing a fixed list of read-only tools and a Markdown plan file, whose path `exit_plan_mode` takes. Approval switches to the chosen editing mode, and feedback goes back to the model. [Plan mode](https://geminicli.com/docs/cli/plan-mode/), [Planning tools](https://github.com/google-gemini/gemini-cli/blob/main/docs/tools/planning.md)
- **Cline:** Plan mode is documented as reading and searching without changing files or running commands, and the conversation carries over to Act mode. [Plan and Act](https://docs.cline.bot/core-workflows/plan-and-act)
