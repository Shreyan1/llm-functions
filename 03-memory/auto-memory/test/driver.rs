// Test driver: reads a scenario input, calls auto_memory, returns the result.
//
// Four kinds of input:
//   {tool: true, max_notes?, max_chars?}             the tool definition
//   {prompt: path}                                   the text for the next session's prompt
//   {path, arguments, max_notes?, max_chars?}        call auto_memory directly (no model)
//   {path, messages}                                 give the model the tool, apply its call;
//                                                    on an error, feed it back once (one retry round)

use serde_json::{json, Value};

#[path = "../auto_memory.rs"]
mod auto_memory;

// The model: (messages, tools) -> reply.
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

fn run_model(start: &[Value], path: &str, llm: Llm) -> Result<Value, String> {
    let mut messages = start.to_vec();
    let mut outcome = "the model did not call memory".to_string();
    for round_number in 1..=2 {
        // the first attempt plus at most one retry
        let reply = llm(&messages, &[auto_memory::auto_memory_tool(50, 200)])?;
        let message = reply["message"].clone();
        let calls = message["tool_calls"].as_array().cloned().unwrap_or_default();
        if calls.is_empty() {
            return Ok(json!({"rounds": round_number, "failed": "the model did not call memory"}));
        }
        let arguments = calls[0]["function"]["arguments"].as_str().unwrap_or("");
        match auto_memory::auto_memory(path, arguments, 50, 200) {
            Ok(mut result) => {
                result["rounds"] = json!(round_number);
                return Ok(result);
            }
            Err(text) => outcome = text,
        }
        // Keep only the call we answered, so every tool call has its result.
        let mut answered = message.clone();
        answered["tool_calls"] = json!([calls[0].clone()]);
        messages.push(answered);
        messages.push(json!({"role": "tool", "tool_call_id": calls[0]["id"], "content": outcome}));
    }
    Ok(json!({"rounds": 2, "failed": outcome}))
}

pub fn run(input: &Value, llm: Llm) -> Result<Value, String> {
    let max_notes = input["max_notes"].as_u64().unwrap_or(50) as usize;
    let max_chars = input["max_chars"].as_u64().unwrap_or(200) as usize;
    if input.get("tool").is_some() {
        return Ok(auto_memory::auto_memory_tool(max_notes, max_chars));
    }
    if let Some(path) = input["prompt"].as_str() {
        return auto_memory::memory_prompt(path).map(Value::String);
    }
    let path = input["path"].as_str().ok_or("input.path must be a string")?;
    if let Some(messages) = input["messages"].as_array() {
        return run_model(messages, path, llm);
    }
    let arguments = input["arguments"].as_str().ok_or("input.arguments must be a string")?;
    auto_memory::auto_memory(path, arguments, max_notes, max_chars)
}
