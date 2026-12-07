// Test driver: reads a scenario input, calls recap, returns the result.

use serde_json::Value;

#[path = "../recap.rs"]
mod recap;

// the model: (messages, tools) -> reply
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

pub fn run(
    input: &Value,
    llm: Llm,
) -> Result<Value, String> {
    let messages = input["messages"].as_array().ok_or("input.messages must be a list")?;
    let max_words = input["max_words"].as_u64().unwrap_or(30) as usize;
    let max_input_chars = input["max_input_chars"].as_u64().unwrap_or(12000) as usize;
    let names = |key: &str| input[key].as_array().map(|a| a.iter().filter_map(|v| v.as_str()).collect::<Vec<_>>());
    let edit_tools = names("edit_tools").unwrap_or(recap::EDIT_TOOLS.to_vec());
    let shell_tools = names("shell_tools").unwrap_or(recap::SHELL_TOOLS.to_vec());
    recap::recap(messages, llm, max_words, max_input_chars, &edit_tools, &shell_tools)
}
