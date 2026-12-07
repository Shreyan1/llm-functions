// Test driver: reads a scenario input, runs the operations, returns the results.

use serde_json::{json, Value};

// The model: (messages, tools) -> reply. Unused here.
type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

#[path = "../session_resume.rs"]
mod session_resume;

pub fn run(
    input: &Value,
    _llm: Llm,
) -> Result<Value, String> {
    let operations = input["operations"].as_array().ok_or("input.operations must be a list")?;
    let mut results: Vec<Value> = Vec::new();
    for op in operations {
        let path = op["path"].as_str().unwrap_or("");
        let outcome = match op["op"].as_str().unwrap_or("") {
            "append_message" => session_resume::append_message(path, &op["message"]).map(|_| Value::Null),
            "append_compaction" => match op["messages"].as_array() {
                Some(messages) => session_resume::append_compaction(path, messages).map(|_| Value::Null),
                None => Err("session_resume: a compaction needs a list of messages".to_string()),
            },
            _ => session_resume::load_session(path),
        };
        results.push(outcome.unwrap_or_else(|error| json!({ "error": error })));
    }
    Ok(Value::Array(results))
}
