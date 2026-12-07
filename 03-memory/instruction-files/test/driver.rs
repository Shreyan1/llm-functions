// Test driver: reads a scenario input, calls instruction_files, returns the result.
// Input: {cwd, root, names?, user_files?, allow?, max_bytes?, max_depth?}. No model is used.
// "write_bytes" writes raw bytes first, for files that are not valid UTF-8.

use serde_json::Value;

#[path = "../instruction_files.rs"]
mod instruction_files;

// The model: (messages, tools) -> reply. This function does not call it.
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

fn strings(value: &Value, default: &[&'static str]) -> Vec<String> {
    match value.as_array() {
        Some(items) => items.iter().map(|item| item.as_str().unwrap_or("").to_string()).collect(),
        None => default.iter().map(|item| item.to_string()).collect(),
    }
}

pub fn run(input: &Value, _llm: Llm) -> Result<Value, String> {
    if let Some(files) = input["write_bytes"].as_object() {
        for (name, values) in files {
            let to_byte = |v: &Value| v.as_u64().unwrap_or(0) as u8;
            let bytes: Vec<u8> = values.as_array().map(|a| a.iter().map(to_byte).collect()).unwrap_or_default();
            std::fs::write(name, bytes).map_err(|e| e.to_string())?;
        }
    }
    let cwd = input["cwd"].as_str().ok_or("input.cwd must be a string")?;
    let root = input["root"].as_str().ok_or("input.root must be a string")?;
    let names = strings(&input["names"], &["AGENTS.md"]);
    let user_files = strings(&input["user_files"], &[]);
    let allow = strings(&input["allow"], &[]);
    let max_bytes = input["max_bytes"].as_u64().unwrap_or(16384) as usize;
    let max_depth = input["max_depth"].as_u64().unwrap_or(4) as usize;
    instruction_files::instruction_files(cwd, root, &as_str(&names), &as_str(&user_files), &as_str(&allow),
                                         max_bytes, max_depth)
}

fn as_str(items: &[String]) -> Vec<&str> {
    items.iter().map(String::as_str).collect()
}
