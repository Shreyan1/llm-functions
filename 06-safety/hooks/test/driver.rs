// Test driver: reads a scenario input, calls run_hooks, returns the verdict.
// Input: {"event", "tool", "arguments", "hooks", "result"?, "result_size"?, "max_bytes"?, "cwd"?}.
// `arguments` is the JSON string a model would send; an object is written out as compact JSON.
// "result_size": n makes the tool's result n letters x, to test input larger than a pipe holds.

use serde_json::Value;

#[path = "../hooks.rs"]
mod hooks;

// The model: (messages, tools) -> reply. This function does not call it.
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

pub fn run(input: &Value, _llm: Llm) -> Result<Value, String> {
    let arguments = match &input["arguments"] {
        Value::String(text) => text.clone(),
        other => serde_json::to_string(other).map_err(|e| e.to_string())?,
    };
    let list = input["hooks"].as_array().ok_or("input.hooks must be a list")?;
    let result = match input["result_size"].as_u64() {
        Some(size) => Some(String::from_utf8(vec![b'x'; size as usize]).map_err(|e| e.to_string())?),
        None => input["result"].as_str().map(str::to_string),
    };
    let max_bytes = input["max_bytes"].as_u64().unwrap_or(10000) as usize;
    hooks::run_hooks(input["event"].as_str().unwrap_or(""), input["tool"].as_str().unwrap_or(""), &arguments, list,
        input["cwd"].as_str().unwrap_or("."), result.as_deref(), max_bytes)
}
