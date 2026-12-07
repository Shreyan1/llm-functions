// Test driver: makes each call in "calls" with one client and returns the replies.

use serde_json::{json, Value};

// The model: (messages, tools) -> reply.
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

pub fn run(input: &Value, llm: Llm) -> Result<Value, String> {
    let calls = input["calls"].as_array().ok_or("input.calls must be a list")?;
    let mut replies = Vec::new();
    for call in calls {
        let messages = call["messages"].as_array().ok_or("call.messages must be a list")?;
        // A missing "tools" means no tools: an empty slice.
        let tools: &[Value] = call["tools"].as_array().map(|t| t.as_slice()).unwrap_or(&[]);
        replies.push(llm(messages, tools)?);
    }
    Ok(json!({ "replies": replies }))
}
