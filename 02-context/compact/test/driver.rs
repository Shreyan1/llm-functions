// Test driver: reads a scenario input, calls compact, returns the result.

use serde_json::{json, Value};

#[path = "../compact.rs"]
mod compact;

// the model: (messages, tools) -> reply
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

pub fn run(
    input: &Value,
    llm: Llm,
) -> Result<Value, String> {
    let messages = input["messages"].as_array().ok_or("input.messages must be a list")?;
    let focus = input["focus"].as_str().unwrap_or("");
    let keep_last = input["keep_last"].as_u64().unwrap_or(0) as usize;
    let max_tool_chars = input["max_tool_chars"].as_u64().unwrap_or(2000) as usize;
    let result = compact::compact(messages, llm, focus, keep_last, max_tool_chars)?;
    Ok(json!({ "messages": result }))
}
