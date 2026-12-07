// Test driver: reads a scenario input, calls advisor, returns the result.
//
// Two kinds of input:
//   {tool: true}                                           the tool definition for the working model
//   {arguments, messages, calls_used, max_calls?, ...}     one advisor call

use serde_json::Value;

#[path = "../advisor.rs"]
mod advisor;

// The model: (messages, tools) -> reply.
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

pub fn run(input: &Value, llm: Llm) -> Result<Value, String> {
    if input.get("tool").is_some() {
        return Ok(advisor::advisor_tool());
    }
    let arguments = input["arguments"].as_str().ok_or("input.arguments must be a string")?;
    let messages: &[Value] = input["messages"].as_array().map(|m| m.as_slice()).unwrap_or(&[]);
    let calls_used = input["calls_used"].as_u64().unwrap_or(0) as usize;
    let max_calls = input["max_calls"].as_u64().unwrap_or(3) as usize;
    let max_context_chars = input["max_context_chars"].as_u64().unwrap_or(8000) as usize;
    let max_answer_chars = input["max_answer_chars"].as_u64().unwrap_or(1500) as usize;
    advisor::advisor(arguments, messages, llm, calls_used, max_calls, max_context_chars, max_answer_chars)
}
