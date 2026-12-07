// task_list - a to-do list the model keeps while it works: a tool definition and its handler.
//
//   const reply = await llm(messages, [taskListTool()]);              // the definition the model reads
//   const result = taskList(call.function.arguments, { previous: tasks });
//   tasks = result.tasks;                                             // keep for the next call; send result.text back
//
// arguments: the call's JSON string. Returns {tasks, text}. Throws an Error whose text is for the model.
// Independent reference code. Not the source of any product.

type Tool = { type: "function"; function: { name: string; description?: string; parameters?: unknown } };
type Task = { content: string; status: string };
type TaskListOptions = { previous?: Task[]; maxTasks?: number };

const STATUSES = ["pending", "in_progress", "completed"] as const;
const MAX_CONTENT_CHARS = 200; // one short line; a long task is usually a paragraph of reasoning
const MAX_QUOTE_CHARS = 60; // model text quoted back in an error is cut to this
const LIST_NAMES = ["todos", "plan", "steps", "items", "task_list"] as const; // what other tools call the list
const CONTENT_NAMES = ["step", "description", "task", "title", "text", "name"] as const; // ... an item's text
const EXAMPLE = '{"tasks": [{"content": "Run the tests", "status": "pending"}]}';
const ERRORS = { // every error text; each {} is filled in order
  not_json: "the arguments are not valid JSON. Send an object such as " + EXAMPLE + ".",
  not_object: "the arguments must be an object with a \"tasks\" list, such as " + EXAMPLE + ", not {}.",
  renamed: "the list must be called \"tasks\". Rename {} to \"tasks\".",
  no_tasks: "the arguments need a \"tasks\" list, such as " + EXAMPLE + ".",
  tasks_type: "\"tasks\" must be a list of tasks, not {}.",
  too_many: "the list has {} tasks, but at most {} are allowed. Merge small steps into larger ones, " +
    "or leave out tasks that are no longer needed.",
  item_type: "task {} is {}. Each task must be an object such as " +
    "{\"content\": \"Run the tests\", \"status\": \"pending\"}.",
  content_renamed: "task {} has no \"content\". Rename {} to \"content\".",
  no_content: "task {} has no \"content\" text. Give each task a \"content\" string saying what to do.",
  empty: "task {} has empty content. Say what the step is, or leave the task out.",
  long: "task {} is {} characters long. Keep each task to one short line of at most {} characters.",
  no_status: "task {} has no \"status\" text. Use \"pending\", \"in_progress\" or \"completed\".",
  bad_status: "task {} has status {}. Use \"pending\", \"in_progress\" or \"completed\". " +
    "To drop a task, leave it out of the list.",
  duplicate: "tasks {} and {} are the same ({}). List each task once.",
  two_active: "tasks {} and {} are both in_progress. Only one task can be in_progress at a time, " +
    "so mark the others pending or completed.",
} as const;

export function taskListTool(maxTasks = 20): Tool {
  return {
    type: "function",
    function: {
      name: "task_list",
      description:
        "Keep a short task list for work with several steps, so you and the user can see the plan " +
        "and how far it has got. Send the whole list every time: it replaces the previous list. " +
        "Each task has content, one short line saying what to do, and a status: " +
        "pending (not started), in_progress (being done now) or completed (finished). " +
        "Have at most one task in_progress. When you finish a task, mark it completed and mark " +
        "the next one in_progress in the same call. Leave out tasks that are no longer needed. " +
        "At most " + maxTasks + " tasks. Do not use this tool for work with only one or two steps.",
      parameters: {
        type: "object",
        properties: {
          tasks: {
            type: "array",
            description: "The whole task list, in order.",
            items: {
              type: "object",
              properties: {
                content: { type: "string", description: "What to do, in one short line." },
                status: { type: "string", enum: [...STATUSES] },
              },
              required: ["content", "status"],
            },
          },
        },
        required: ["tasks"],
      },
    },
  };
}

export function taskList(arguments_: string, options: TaskListOptions = {}): { tasks: Task[]; text: string } {
  const maxTasks = options.maxTasks ?? 20;
  if (maxTasks < 1) throw new Error("task_list: max_tasks must be 1 or more");
  // 1. Parse the arguments: a JSON object with a "tasks" list.
  let args: unknown;
  try {
    args = JSON.parse(arguments_);
  } catch {
    throw fail("not_json");
  }
  if (!isObject(args)) throw fail("not_object", kind(args));
  if (!("tasks" in args)) {
    const other = LIST_NAMES.find((name) => name in args); // a name learnt from another tool
    throw other ? fail("renamed", quote(other)) : fail("no_tasks");
  }
  let items = args.tasks;
  if (typeof items === "string") {
    items = decodeList(items); // small models often send the list as JSON text inside the JSON
  }
  if (!Array.isArray(items)) throw fail("tasks_type", kind(items));
  if (items.length > maxTasks) throw fail("too_many", items.length, maxTasks);

  // 2. Check each task, and the list as a whole: no repeats, at most one in progress.
  const tasks: Task[] = [];
  const seen = new Map<string, number>(); // content -> task number
  let active = 0;
  for (const [index, item] of (items as unknown[]).entries()) {
    const number = index + 1;
    const task = checkTask(item, number);
    const earlier = seen.get(task.content);
    if (earlier !== undefined) throw fail("duplicate", earlier, number, quote(task.content));
    if (task.status === "in_progress" && active) throw fail("two_active", active, number);
    seen.set(task.content, number);
    active = task.status === "in_progress" ? number : active;
    tasks.push(task);
  }

  // 3. Render the list for the model, with a nudge when it has stalled.
  if (tasks.length === 0) return { tasks, text: "The task list is now empty." };
  const done = tasks.filter((task) => task.status === "completed").length;
  let head = "Task list updated, " + done + " of " + tasks.length + " completed.";
  if (sameTasks(tasks, options.previous ?? [])) { // small models resend the same list instead of working
    head = "Task list unchanged, " + done + " of " + tasks.length + " completed. Do the next step of the work " +
      "instead of sending the same list again.";
  }
  const lines = [head, ...tasks.map((task, i) => (i + 1) + ". [" + task.status + "] " + task.content)];
  if (done === tasks.length) {
    lines.push("All tasks are completed.");
  } else if (!active) {
    lines.push("No task is in_progress. Mark the next task in_progress when you start it.");
  }
  return { tasks, text: lines.join("\n") };
}

function checkTask(item: unknown, number: number): Task {
  if (!isObject(item)) throw fail("item_type", number, kind(item));
  const text = item.content;
  if (typeof text !== "string") {
    const other = CONTENT_NAMES.find((name) => typeof item[name] === "string");
    throw other ? fail("content_renamed", number, quote(other)) : fail("no_content", number);
  }
  const content = text.split(/[ \t\r\n]+/).filter((part) => part).join(" "); // one line, single spaces
  if (!content) throw fail("empty", number);
  const length = Array.from(content).length; // code points, not UTF-16 units
  if (length > MAX_CONTENT_CHARS) throw fail("long", number, length, MAX_CONTENT_CHARS);
  const status = item.status;
  if (typeof status !== "string") throw fail("no_status", number);
  const trimmed = status.replace(/^[ \t\r\n]+|[ \t\r\n]+$/g, "");
  const normal = trimmed.toLowerCase().replaceAll(" ", "_").replaceAll("-", "_"); // "In Progress", "in-progress"
  if (!(STATUSES as readonly string[]).includes(normal)) throw fail("bad_status", number, quote(status));
  return { content, status: normal };
}

function decodeList(text: string): unknown {
  // The list itself, if text is a JSON list; otherwise text, unchanged, for the error to name.
  try {
    const value: unknown = JSON.parse(text);
    return Array.isArray(value) ? value : text;
  } catch {
    return text;
  }
}

function sameTasks(tasks: Task[], previous: Task[]): boolean {
  // Compare content and status only, so extra fields in previous never matter.
  if (tasks.length !== previous.length) return false;
  return tasks.every((task, i) => task.content === previous[i].content && task.status === previous[i].status);
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function kind(value: unknown): string {
  if (value === null) return "null";
  if (typeof value === "boolean") return "a boolean";
  if (typeof value === "number") return "a number";
  if (typeof value === "string") return "a string";
  return Array.isArray(value) ? "a list" : "an object";
}

function quote(text: string): string {
  // Model text as a JSON string, cut short so an error cannot flood the context.
  const chars = Array.from(text);
  return JSON.stringify(chars.length <= MAX_QUOTE_CHARS ? text : chars.slice(0, MAX_QUOTE_CHARS).join("") + "...");
}

function fail(key: keyof typeof ERRORS, ...values: (string | number)[]): Error {
  // Fill each {} in order. Not a template, because the example JSON in the texts has braces of its own.
  const parts = ERRORS[key].split("{}");
  return new Error("task_list: " + parts[0] + parts.slice(1).map((part, i) => String(values[i]) + part).join(""));
}
