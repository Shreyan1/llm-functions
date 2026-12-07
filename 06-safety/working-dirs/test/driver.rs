// Test driver: reads a scenario input, runs its steps against one working-folder state, returns the results.
//
// Input: {steps: [...]}. Each step is one call; its result, or {error}, is recorded, and the state carries on:
//   {op: "start", root, home?, allow_broad?}
//   {op: "add", path, allow_broad?, max_dirs?}      {op: "remove", path}      {op: "cd", path}
//   {op: "check", path}                              {op: "describe"}
// A step may carry its own "state", used instead of the one carried on (to test a broken state).

use serde_json::{json, Value};

#[path = "../working_dirs.rs"]
mod working_dirs;

// The model: (messages, tools) -> reply. This function does not call it.
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

fn call(step: &Value, state: &Value) -> Result<Value, String> {
    let text = |key: &str| step[key].as_str().unwrap_or("").to_string();
    let allow_broad = step["allow_broad"].as_bool().unwrap_or(false);
    match step["op"].as_str().unwrap_or("") {
        "start" => working_dirs::start_dirs(&text("root"), &text("home"), allow_broad),
        "add" => {
            let max_dirs = step["max_dirs"].as_u64().map_or(8, |n| n as usize);
            working_dirs::add_dir(state, &text("path"), allow_broad, max_dirs)
        }
        "remove" => working_dirs::remove_dir(state, &text("path")),
        "cd" => working_dirs::change_dir(state, &text("path")),
        "check" => working_dirs::check_path(state, &text("path")),
        _ => working_dirs::describe_dirs(state),
    }
}

pub fn run(input: &Value, _llm: Llm) -> Result<Value, String> {
    let mut state = Value::Null;
    let mut results: Vec<Value> = Vec::new();
    for step in input["steps"].as_array().ok_or("input.steps must be a list")? {
        let use_state = step.get("state").unwrap_or(&state);
        match call(step, use_state) {
            Err(error) => results.push(json!({"error": error})),
            Ok(out) => {
                let next = if step["op"] == "start" { Some(out.clone()) } else { out.get("state").cloned() };
                results.push(out);
                if let Some(next) = next { state = next; }
            }
        }
    }
    Ok(json!(results))
}
