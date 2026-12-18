# task-list

`task-list` is a model-callable to-do tool that checks each list the model sends and shows it back, keeping multi-step work on track.

Known as: `TodoWrite` (Claude Code), `update_plan` (Codex CLI), `todowrite` (opencode), `write_todos` (Gemini CLI), Focus Chain (Cline), plan tool, to-do list.

## What it does

On a long job an agent can lose its place, so the model writes its plan down and ticks steps off. `task-list` is that tool in two parts. `task_list_tool()` returns the tool definition the model reads, and `task_list` is the handler that runs each call.

The model sends ==the whole list every time==, each task with a short `content` line and a `status` of `pending`, `in_progress` or `completed`. The handler checks it and returns the cleaned tasks for you to keep, plus a short text to send back as the tool result. For example:

```python
task_list('{"tasks": [{"content": "Read cli.py", "status": "in_progress"},
                      {"content": "Run the tests", "status": "pending"}]}')
->  Task list updated, 0 of 2 completed.
    1. [in_progress] Read cli.py
    2. [pending] Run the tests
```

## The problem

A plan only helps if it stays right, and small models are careless with shapes. Without checks, three things go wrong:

- **Bad shapes pass silently:** Plain strings, a list called `todos` or a status of `done` leave holes in the list, and the model never learns why.
- **Vague errors waste turns:** "Invalid arguments" gives a small model nothing to act on, so it sends the same call again.
- **The plan stalls:** The model resends the same list instead of working, or marks a step finished and starts nothing.

So every check here ends in an error that names ==the exact fix==, such as a key to rename or a task number.

## Flowchart

The whole function at a glance. Every exit on the right is an error written for the model.

```flowchart
start: TASK_LIST(arguments, previous, max_tasks)
if: Not a JSON object with "tasks"? | yes: end: Error naming the fix
step: Decode a list that was sent as JSON text
if: Not a list, or too many tasks? | yes: end: Error
loop:
if: More tasks to check? | no: exit
if: Task shape or status wrong? | yes: end: Error naming task n
if: A repeat, or a second in_progress? | yes: end: Error naming both tasks
step: Keep the cleaned task
again:
if: No tasks left in the list? | yes: end: Say the list is now empty
if: Same list as last time? | yes: step: Say so and ask for the next step
step: One line per task, then a nudge if work has stalled
end: Return the tasks and the text
```

## Algorithm

The same path in words. Steps 1 and 2 find the list, steps 3 and 4 check it, and steps 5 and 6 write the reply.

1. **Parse:** Read the arguments as JSON, which must be an object with a `tasks` list. If the list sits under another tool's name, such as `todos`, the error says which key to rename. {lines 1-4}
2. **Unwrap:** A list sent as a JSON string inside the JSON is decoded, because it can only mean one thing. The result must be a list of at most `max_tasks` tasks. {lines 5-8}
3. **Check each task:** Each task needs `content` text, put on one line and 1 to 200 characters long, and a `status`. The status is read loosely, so `In Progress` counts as `in_progress`, but any other word is an error. Other fields such as `id` are dropped. {lines 9-11}
4. **Check the list:** The same task twice, or a second task in progress, is an error naming both task numbers. {lines 12-16}
5. **Summarise:** An empty list clears the plan. Otherwise the first line counts the completed tasks and says when the list equals `previous`, because then the model should be working, not planning. {lines 17-19}
6. **Render:** One line per task follows, with its status word. A last line says when everything is done, or when nothing is in progress though tasks remain. {lines 20-23}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
TASK_LIST(arguments, previous, max_tasks)
 1  if max_tasks < 1 then error
 2  args ← arguments parsed as JSON, or error NOT_JSON
 3  if args is not an object then error NOT_OBJECT(kind of args)
 4  if args has no "tasks" then error RENAMED(other name found) or NO_TASKS
 5  items ← args.tasks
 6  if items is text that parses to a list then items ← that list
 7  if items is not a list then error TASKS_TYPE(kind of items)
 8  if length(items) > max_tasks then error TOO_MANY
 9  tasks ← [ ]; seen ← empty map; active ← 0
10  for each item, numbered n from 1, in items do
11      task ← CHECK(item, n)
12      if task.content is in seen then error DUPLICATE(seen[task.content], n)
13      if task.status = "in_progress" and active ≠ 0 then error TWO_ACTIVE
14      seen[task.content] ← n
15      if task.status = "in_progress" then active ← n
16      append task to tasks
17  if tasks is empty then return tasks, "The task list is now empty."
18  done ← number of tasks whose status is "completed"
19  head ← UNCHANGED(done) if tasks = previous else UPDATED(done)
20  text ← head, then "n. [status] content" for each task
21  if done = length(tasks) then add "All tasks are completed." to text
22  else if active = 0 then add "No task is in_progress..." to text
23  return tasks, text
```

```pseudocode
CHECK(item, n)
1  if item is not an object then error ITEM_TYPE(n, kind of item)
2  if item.content is not text then error CONTENT_RENAMED(other name) or NO_CONTENT
3  content ← the words of item.content joined by single spaces
4  if content = "" then error EMPTY(n)
5  if length(content) > 200 then error LONG(n)
6  if item.status is not text then error NO_STATUS(n)
7  status ← item.status trimmed, lower case, spaces and hyphens made "_"
8  if status is not pending, in_progress or completed then error BAD_STATUS(n)
9  return {content, status}
```

The "other name" in line 4 and `CHECK` line 2 comes from a short fixed list of names other tools use, such as `todos`, `plan` and `step`, so the hint is the same in every language.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Whole list, or one task at a time?** The whole list, as opencode and Gemini CLI document for their to-do tools. A small model gets task ids wrong, and a full list has nothing to look up.
- **Repair a bad shape, or reject it?** Reject it, with the fix spelled out. Only a list sent as a JSON string and the spelling of a status are repaired, because each has one possible meaning. Guessing a status for a bare string could mark unfinished work as done.
- **Why only three statuses?** Fewer words for a small model to choose from. A task no longer needed is left out, as the error for a bad status says.
- **Why at most one task in progress?** It makes the model finish one step before starting the next, so the reply shows plainly what is being done now.
- **Why reject repeats?** A small model stuck in a loop repeats items, which makes the count wrong.
- **Why only the first error?** Each error then asks for one change, at the cost of extra rounds when a call has several faults.
- **Where does the list live?** With the caller. You pass the last `tasks` back in as `previous`, and can save them with the session or show them on screen.

## Use it

Send the definition with each request, run every `task_list` call, and keep the tasks for the next call.

```python
from task_list import task_list, task_list_tool, TaskListError

tasks = []
reply = llm(messages, [task_list_tool()] + other_tools)
messages.append(reply["message"])
for call in reply["message"].get("tool_calls", []):
    if call["function"]["name"] == "task_list":
        try:
            result = task_list(call["function"]["arguments"], previous=tasks)
            tasks, text = result["tasks"], result["text"]
        except TaskListError as e:
            text = str(e)   # the error text is written for the model
        messages.append({"role": "tool", "tool_call_id": call["id"], "content": text})
```

## Code

The same function in three languages. Each file is complete on its own, with the same error texts.

{{code}}

## On local models

The slips a small model is likely to make, each with a scripted test. No local model has been run against this function yet.

- **Plain strings instead of objects:** The error shows one task written out in full, which a scripted model then copies on its retry.
- **Names from other tools:** A list called `todos`, or `step` in place of `content`, gets an error naming the key to rename.
- **Status spelling:** `In Progress` and `COMPLETED` are accepted. `done` is not, and the error lists the three words that work.
- **Resending the same list:** The reply says nothing changed and asks for the next step of the work (pseudocode line 19).
- **Not starting the next step:** The reply ends with a reminder when tasks remain and none is in progress (pseudocode line 22).

## How it was tested

{{verified}}

## In real tools

Five tools that solve the same problem, and what each is documented as doing. Nothing here is copied from them.

- **Claude Code:** `TodoWrite` is documented as taking `todos` with `content`, `status` and `activeForm`, and as now off by default in favour of separate task tools. [TypeScript reference](https://code.claude.com/docs/en/agent-sdk/typescript#todowrite)
- **Codex CLI:** `update_plan` is documented as taking `plan` items with `step` and `status`, at most one in progress. [plan_spec.rs](https://github.com/openai/codex/blob/1c55bb2702fa4fbbccbf21057d344240744b5041/codex-rs/core/src/tools/handlers/plan_spec.rs)
- **opencode:** `todowrite` is documented as replacing the list on every call, with a `cancelled` status too. [todo.ts](https://github.com/anomalyco/opencode/blob/a152d11d072499a97593107bf90379b83aad107f/packages/core/src/tool/plugin/todo.ts)
- **Gemini CLI:** `write_todos` is documented as adding `blocked` and `cancelled`, with one task in progress. [Todo tool](https://github.com/google-gemini/gemini-cli/blob/main/docs/tools/todos.md)
- **Cline:** Focus Chain kept a to-do list during long tasks and is now documented as deprecated. [Deprecations](https://docs.cline.bot/resources/deprecations)
