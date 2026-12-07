// Test driver: reads a scenario input, calls init, returns the result.
// Input: {root, names?, max_chars?, max_entries?, max_bytes?, focus?}.
// "write_bytes" writes raw bytes first, for files that are not valid UTF-8.

use serde_json::Value;

#[path = "../init.rs"]
mod init;

// the model: (messages, tools) -> reply
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

pub fn run(input: &Value, llm: Llm) -> Result<Value, String> {
    if let Some(files) = input["write_bytes"].as_object() {
        for (name, values) in files {
            let to_byte = |v: &Value| v.as_u64().unwrap_or(0) as u8;
            let bytes: Vec<u8> = values.as_array().map(|a| a.iter().map(to_byte).collect()).unwrap_or_default();
            std::fs::write(name, bytes).map_err(|e| e.to_string())?;
        }
    }
    let root = input["root"].as_str().ok_or("input.root must be a string")?;
    let names: Vec<&str> = match input["names"].as_array() {
        Some(items) => items.iter().map(|item| item.as_str().unwrap_or("")).collect(),
        None => vec!["AGENTS.md"],
    };
    let max_chars = input["max_chars"].as_u64().unwrap_or(2000) as usize;
    let max_entries = input["max_entries"].as_u64().unwrap_or(50) as usize;
    let max_bytes = input["max_bytes"].as_u64().unwrap_or(16384) as usize;
    let focus = input["focus"].as_str().unwrap_or("");
    init::init(root, llm, &names, max_chars, max_entries, max_bytes, focus)
}
