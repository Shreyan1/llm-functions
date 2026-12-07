// task_list - a to-do list the model keeps while it works: a tool definition and its handler.
//
//   let reply = llm(&messages, &[task_list_tool(20)])?;              // the definition the model reads
//   let result = task_list(arguments, &tasks, 20)?;                   // arguments: the call's JSON string
//   tasks = result["tasks"].as_array().cloned().unwrap_or_default();  // keep for the next call; send result["text"]
//
// Returns {"tasks", "text"}, or Err with a text for the model. No model calls.
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};
use std::collections::HashMap;
use std::fmt::Display;

const STATUSES: [&str; 3] = ["pending", "in_progress", "completed"];
const MAX_CONTENT_CHARS: usize = 200; // one short line; a long task is usually a paragraph of reasoning
const MAX_QUOTE_CHARS: usize = 60; // model text quoted back in an error is cut to this
const LIST_NAMES: [&str; 5] = ["todos", "plan", "steps", "items", "task_list"]; // what other tools call the list
const CONTENT_NAMES: [&str; 6] = ["step", "description", "task", "title", "text", "name"]; // ... an item's text
const SPACE: &[char] = &[' ', '\t', '\r', '\n']; // what counts as whitespace, spelled out so all three languages agree
const ERRORS: &[(&str, &str)] = &[ // every error text; each {} is filled in order
    ("not_json", "the arguments are not valid JSON. Send an object such as \
{\"tasks\": [{\"content\": \"Run the tests\", \"status\": \"pending\"}]}."),
    ("not_object", "the arguments must be an object with a \"tasks\" list, such as \
{\"tasks\": [{\"content\": \"Run the tests\", \"status\": \"pending\"}]}, not {}."),
    ("renamed", "the list must be called \"tasks\". Rename {} to \"tasks\"."),
    ("no_tasks", "the arguments need a \"tasks\" list, such as \
{\"tasks\": [{\"content\": \"Run the tests\", \"status\": \"pending\"}]}."),
    ("tasks_type", "\"tasks\" must be a list of tasks, not {}."),
    ("too_many", "the list has {} tasks, but at most {} are allowed. Merge small steps into larger ones, \
or leave out tasks that are no longer needed."),
    ("item_type", "task {} is {}. Each task must be an object such as \
{\"content\": \"Run the tests\", \"status\": \"pending\"}."),
    ("content_renamed", "task {} has no \"content\". Rename {} to \"content\"."),
    ("no_content", "task {} has no \"content\" text. Give each task a \"content\" string saying what to do."),
    ("empty", "task {} has empty content. Say what the step is, or leave the task out."),
    ("long", "task {} is {} characters long. Keep each task to one short line of at most {} characters."),
    ("no_status", "task {} has no \"status\" text. Use \"pending\", \"in_progress\" or \"completed\"."),
    ("bad_status", "task {} has status {}. Use \"pending\", \"in_progress\" or \"completed\". \
To drop a task, leave it out of the list."),
    ("duplicate", "tasks {} and {} are the same ({}). List each task once."),
    ("two_active", "tasks {} and {} are both in_progress. Only one task can be in_progress at a time, \
so mark the others pending or completed."),
];

pub fn task_list_tool(max_tasks: usize) -> Value {
    json!({
        "type": "function",
        "function": {
            "name": "task_list",
            "description": format!("Keep a short task list for work with several steps, so you and the user can see \
the plan and how far it has got. Send the whole list every time: it replaces the previous list. \
Each task has content, one short line saying what to do, and a status: \
pending (not started), in_progress (being done now) or completed (finished). \
Have at most one task in_progress. When you finish a task, mark it completed and mark \
the next one in_progress in the same call. Leave out tasks that are no longer needed. \
At most {max_tasks} tasks. Do not use this tool for work with only one or two steps."),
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
                                "status": {"type": "string", "enum": STATUSES}
                            },
                            "required": ["content", "status"]
                        }
                    }
                },
                "required": ["tasks"]
            }
        }
    })
}

pub fn task_list(arguments: &str, previous: &[Value], max_tasks: usize) -> Result<Value, String> {
    if max_tasks < 1 { return Err("task_list: max_tasks must be 1 or more".to_string()); }
    // 1. Parse the arguments: a JSON object with a "tasks" list.
    let args: Value = serde_json::from_str(arguments).map_err(|_| fail("not_json", &[]))?;
    let Some(args) = args.as_object() else { return Err(fail("not_object", &[&kind(&args)])) };
    let Some(items) = args.get("tasks") else {
        // a name learnt from another tool
        return Err(match LIST_NAMES.iter().find(|name| args.contains_key(**name)) {
            Some(other) => fail("renamed", &[&quote(other)]),
            None => fail("no_tasks", &[]),
        });
    };
    let decoded = decode_list(items); // small models often send the list as JSON text inside the JSON
    let Some(items) = decoded.as_array() else { return Err(fail("tasks_type", &[&kind(items)])) };
    if items.len() > max_tasks { return Err(fail("too_many", &[&items.len(), &max_tasks])); }

    // 2. Check each task, and the list as a whole: no repeats, at most one in progress.
    let mut tasks: Vec<Value> = Vec::new();
    let mut seen: HashMap<String, usize> = HashMap::new(); // content -> task number
    let mut active = 0;
    for (index, item) in items.iter().enumerate() {
        let number = index + 1;
        let (content, status) = check_task(item, number)?;
        if let Some(earlier) = seen.get(&content) {
            return Err(fail("duplicate", &[earlier, &number, &quote(&content)]));
        }
        if status == "in_progress" && active > 0 {
            return Err(fail("two_active", &[&active, &number]));
        }
        if status == "in_progress" { active = number; }
        tasks.push(json!({"content": content, "status": status}));
        seen.insert(content, number);
    }

    // 3. Render the list for the model, with a nudge when it has stalled.
    if tasks.is_empty() {
        return Ok(json!({"tasks": tasks, "text": "The task list is now empty."}));
    }
    let done = tasks.iter().filter(|task| task["status"] == "completed").count();
    let mut head = format!("Task list updated, {done} of {} completed.", tasks.len());
    if same_tasks(&tasks, previous) { // small models resend the same list instead of working
        head = format!("Task list unchanged, {done} of {} completed. Do the next step of the work \
instead of sending the same list again.", tasks.len());
    }
    let mut lines = vec![head];
    for (i, task) in tasks.iter().enumerate() {
        let (status, content) = (task["status"].as_str().unwrap_or(""), task["content"].as_str().unwrap_or(""));
        lines.push(format!("{}. [{status}] {content}", i + 1));
    }
    if done == tasks.len() {
        lines.push("All tasks are completed.".to_string());
    } else if active == 0 {
        lines.push("No task is in_progress. Mark the next task in_progress when you start it.".to_string());
    }
    Ok(json!({"tasks": tasks, "text": lines.join("\n")}))
}

fn check_task(item: &Value, number: usize) -> Result<(String, String), String> {
    let Some(item) = item.as_object() else { return Err(fail("item_type", &[&number, &kind(item)])) };
    let Some(content) = item.get("content").and_then(Value::as_str) else {
        return Err(match CONTENT_NAMES.iter().find(|name| item.get(**name).is_some_and(Value::is_string)) {
            Some(other) => fail("content_renamed", &[&number, &quote(other)]),
            None => fail("no_content", &[&number]),
        });
    };
    let content = content.split(SPACE).filter(|part| !part.is_empty()).collect::<Vec<_>>().join(" "); // one line
    if content.is_empty() { return Err(fail("empty", &[&number])); }
    let length = content.chars().count(); // code points, not bytes
    if length > MAX_CONTENT_CHARS {
        return Err(fail("long", &[&number, &length, &MAX_CONTENT_CHARS]));
    }
    let Some(status) = item.get("status").and_then(Value::as_str) else { return Err(fail("no_status", &[&number])) };
    let normal = status.trim_matches(SPACE).to_lowercase().replace([' ', '-'], "_"); // "In Progress", "in-progress"
    if !STATUSES.contains(&normal.as_str()) {
        return Err(fail("bad_status", &[&number, &quote(status)]));
    }
    Ok((content, normal))
}

fn same_tasks(tasks: &[Value], previous: &[Value]) -> bool {
    // Compare content and status only, so extra fields in previous never matter.
    tasks.len() == previous.len()
        && tasks.iter().zip(previous).all(|(t, p)| t["content"] == p["content"] && t["status"] == p["status"])
}

fn decode_list(value: &Value) -> Value {
    // The list itself, if value is a JSON list written as text; otherwise value, unchanged, for the error to name.
    let parsed = value.as_str().and_then(|text| serde_json::from_str::<Value>(text).ok());
    parsed.filter(Value::is_array).unwrap_or_else(|| value.clone())
}

fn kind(value: &Value) -> &'static str {
    match value {
        Value::Null => "null",
        Value::Bool(_) => "a boolean",
        Value::Number(_) => "a number",
        Value::String(_) => "a string",
        Value::Array(_) => "a list",
        Value::Object(_) => "an object",
    }
}

fn quote(text: &str) -> String {
    // Model text as a JSON string, cut short so an error cannot flood the context. Cut by code points.
    let mut clipped: String = text.chars().take(MAX_QUOTE_CHARS).collect();
    if text.chars().count() > MAX_QUOTE_CHARS {
        clipped += "...";
    }
    Value::String(clipped).to_string()
}

fn fail(key: &str, values: &[&dyn Display]) -> String {
    // Fill each {} in order. Not format!, because the example JSON in the texts has braces of its own.
    let template = ERRORS.iter().find(|(k, _)| *k == key).map_or("", |(_, t)| t);
    let mut parts = template.split("{}");
    let mut out = format!("task_list: {}", parts.next().unwrap_or(""));
    for (part, value) in parts.zip(values) {
        out += &format!("{value}{part}");
    }
    out
}
