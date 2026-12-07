# task_list - a to-do list the model keeps while it works: a tool definition and its handler.
#
#   reply = llm(messages, [task_list_tool()])                       # the definition the model reads
#   result = task_list(call["function"]["arguments"], previous=tasks)
#   tasks = result["tasks"]                                         # keep for the next call; send result["text"] back
#
# arguments: the call's JSON string. Returns {"tasks", "text"}. Raises TaskListError, whose text is for the model.
# Independent reference code. Not the source of any product.

import json
import re

STATUSES = ("pending", "in_progress", "completed")
MAX_CONTENT_CHARS = 200  # one short line; a long task is usually a paragraph of reasoning
MAX_QUOTE_CHARS = 60  # model text quoted back in an error is cut to this
LIST_NAMES = ("todos", "plan", "steps", "items", "task_list")  # what other tools call the list
CONTENT_NAMES = ("step", "description", "task", "title", "text", "name")  # what other tools call an item's text
EXAMPLE = '{"tasks": [{"content": "Run the tests", "status": "pending"}]}'
ERRORS = {  # rule: allow R6 because this table is only read. Every error text; each {} is filled in order
    "not_json": "the arguments are not valid JSON. Send an object such as " + EXAMPLE + ".",
    "not_object": "the arguments must be an object with a \"tasks\" list, such as " + EXAMPLE + ", not {}.",
    "renamed": "the list must be called \"tasks\". Rename {} to \"tasks\".",
    "no_tasks": "the arguments need a \"tasks\" list, such as " + EXAMPLE + ".",
    "tasks_type": "\"tasks\" must be a list of tasks, not {}.",
    "too_many": "the list has {} tasks, but at most {} are allowed. Merge small steps into larger ones, "
                "or leave out tasks that are no longer needed.",
    "item_type": "task {} is {}. Each task must be an object such as "
                 "{\"content\": \"Run the tests\", \"status\": \"pending\"}.",
    "content_renamed": "task {} has no \"content\". Rename {} to \"content\".",
    "no_content": "task {} has no \"content\" text. Give each task a \"content\" string saying what to do.",
    "empty": "task {} has empty content. Say what the step is, or leave the task out.",
    "long": "task {} is {} characters long. Keep each task to one short line of at most {} characters.",
    "no_status": "task {} has no \"status\" text. Use \"pending\", \"in_progress\" or \"completed\".",
    "bad_status": "task {} has status {}. Use \"pending\", \"in_progress\" or \"completed\". "
                  "To drop a task, leave it out of the list.",
    "duplicate": "tasks {} and {} are the same ({}). List each task once.",
    "two_active": "tasks {} and {} are both in_progress. Only one task can be in_progress at a time, "
                  "so mark the others pending or completed.",
}


def task_list_tool(max_tasks=20):
    return {
        "type": "function",
        "function": {
            "name": "task_list",
            "description": (
                "Keep a short task list for work with several steps, so you and the user can see the plan "
                "and how far it has got. Send the whole list every time: it replaces the previous list. "
                "Each task has content, one short line saying what to do, and a status: "
                "pending (not started), in_progress (being done now) or completed (finished). "
                "Have at most one task in_progress. When you finish a task, mark it completed and mark "
                "the next one in_progress in the same call. Leave out tasks that are no longer needed. "
                "At most %d tasks. Do not use this tool for work with only one or two steps." % max_tasks
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "tasks": {
                        "type": "array",
                        "description": "The whole task list, in order.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "content": {"type": "string", "description": "What to do, in one short line."},
                                "status": {"type": "string", "enum": list(STATUSES)},
                            },
                            "required": ["content", "status"],
                        },
                    },
                },
                "required": ["tasks"],
            },
        },
    }


class TaskListError(Exception):
    pass


def task_list(arguments, previous=None, max_tasks=20):
    if max_tasks < 1:
        raise TaskListError("task_list: max_tasks must be 1 or more")
    # 1. Parse the arguments: a JSON object with a "tasks" list.
    try:
        args = json.loads(arguments)
    except ValueError:
        raise fail("not_json") from None
    if not isinstance(args, dict):
        raise fail("not_object", kind(args))
    if "tasks" not in args:
        other = next((name for name in LIST_NAMES if name in args), None)  # a name learnt from another tool
        raise fail("renamed", quote(other)) if other else fail("no_tasks")
    items = args["tasks"]
    if isinstance(items, str):
        items = decode_list(items)  # small models often send the list as JSON text inside the JSON
    if not isinstance(items, list):
        raise fail("tasks_type", kind(items))
    if len(items) > max_tasks:
        raise fail("too_many", len(items), max_tasks)

    # 2. Check each task, and the list as a whole: no repeats, at most one in progress.
    tasks, seen, active = [], {}, 0  # seen: content -> task number
    for number, item in enumerate(items, 1):
        task = check_task(item, number)
        if task["content"] in seen:
            raise fail("duplicate", seen[task["content"]], number, quote(task["content"]))
        if task["status"] == "in_progress" and active:
            raise fail("two_active", active, number)
        seen[task["content"]] = number
        active = number if task["status"] == "in_progress" else active
        tasks.append(task)

    # 3. Render the list for the model, with a nudge when it has stalled.
    if not tasks:
        return {"tasks": tasks, "text": "The task list is now empty."}
    done = sum(1 for task in tasks if task["status"] == "completed")
    head = "Task list updated, %d of %d completed." % (done, len(tasks))
    if same_tasks(tasks, list(previous or ())):  # small models resend the same list instead of working
        head = "Task list unchanged, %d of %d completed. Do the next step of the work " \
               "instead of sending the same list again." % (done, len(tasks))
    lines = [head] + ["%d. [%s] %s" % (n, task["status"], task["content"]) for n, task in enumerate(tasks, 1)]
    if done == len(tasks):
        lines.append("All tasks are completed.")
    elif not active:
        lines.append("No task is in_progress. Mark the next task in_progress when you start it.")
    return {"tasks": tasks, "text": "\n".join(lines)}


def check_task(item, number):
    if not isinstance(item, dict):
        raise fail("item_type", number, kind(item))
    content = item.get("content")
    if not isinstance(content, str):
        other = next((name for name in CONTENT_NAMES if isinstance(item.get(name), str)), None)
        raise fail("content_renamed", number, quote(other)) if other else fail("no_content", number)
    content = " ".join(part for part in re.split("[ \t\r\n]+", content) if part)  # one line, single spaces
    if not content:
        raise fail("empty", number)
    if len(content) > MAX_CONTENT_CHARS:
        raise fail("long", number, len(content), MAX_CONTENT_CHARS)
    status = item.get("status")
    if not isinstance(status, str):
        raise fail("no_status", number)
    normal = status.strip(" \t\r\n").lower().replace(" ", "_").replace("-", "_")  # "In Progress", "in-progress"
    if normal not in STATUSES:
        raise fail("bad_status", number, quote(status))
    return {"content": content, "status": normal}


def same_tasks(tasks, previous):
    # Compare content and status only, so extra fields in previous never matter.
    if len(tasks) != len(previous):
        return False
    pairs = zip(tasks, previous, strict=True)
    return all(t["content"] == p.get("content") and t["status"] == p.get("status") for t, p in pairs)


def decode_list(text):
    # The list itself, if text is a JSON list; otherwise text, unchanged, for the error to name.
    try:
        value = json.loads(text)
    except ValueError:
        return text
    return value if isinstance(value, list) else text


def kind(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "a boolean"
    if isinstance(value, (int, float)):
        return "a number"
    if isinstance(value, str):
        return "a string"
    return "a list" if isinstance(value, list) else "an object"


def quote(text):
    # Model text as a JSON string, cut short so an error cannot flood the context.
    clipped = text if len(text) <= MAX_QUOTE_CHARS else text[:MAX_QUOTE_CHARS] + "..."
    return json.dumps(clipped, ensure_ascii=False)


def fail(key, *values):
    # Fill each {} in order. Not str.format, because the example JSON in the texts has braces of its own.
    parts = ERRORS[key].split("{}")
    return TaskListError("task_list: " + parts[0] + "".join(str(v) + p for v, p in zip(values, parts[1:], strict=True)))
