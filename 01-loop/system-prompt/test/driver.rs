// Test driver: reads a scenario input, calls build_system_prompt, returns the result.
// The function never calls a model, so the client is not used.

use serde_json::Value;

#[path = "../system_prompt.rs"]
mod system_prompt;

// the model: (messages, tools) -> reply
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

pub fn run(
    input: &Value,
    _llm: Llm,
) -> Result<Value, String> {
    let empty: Vec<Value> = Vec::new();
    let role = input["role"].as_str().unwrap_or("");
    let tools = input["tools"].as_array().unwrap_or(&empty);
    let instructions = input["instructions"].as_array().unwrap_or(&empty);
    let budget = input["budget"].as_u64().unwrap_or(0) as usize;
    system_prompt::build_system_prompt(role, &input["env"], tools, instructions, budget)
}
