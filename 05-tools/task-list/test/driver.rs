// Test driver: reads a scenario input, calls task_list, returns the result.
//
// Three kinds of input:
//   {tool: true, max_tasks?}                 the tool definition
//   {arguments, previous?, max_tasks?}       call task_list directly (no model)
//   {messages, previous?}                    give the model the tool, apply its call;
//                                            on an error, feed it back once (one retry round)

use serde_json::{json, Value};

#[path = "../task_list.rs"]
mod task_list;

// The model: (messages, tools) -> reply.
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

fn run_model(start: &[Value], previous: &[Value], llm: Llm) -> Result<Value, String> {
    let mut messages = start.to_vec();
    let mut outcome = "the model did not call task_list".to_string();
    for round_number in 1..=2 {
        // the first attempt plus at most one retry
        let reply = llm(&messages, &[task_list::task_list_tool(20)])?;
        let message = reply["message"].clone();
        let calls = message["tool_calls"].as_array().cloned().unwrap_or_default();
        if calls.is_empty() {
            return Ok(json!({"rounds": round_number, "failed": "the model did not call task_list"}));
        }
        let arguments = calls[0]["function"]["arguments"].as_str().unwrap_or("");
        match task_list::task_list(arguments, previous, 20) {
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
    let max_tasks = input["max_tasks"].as_u64().unwrap_or(20) as usize;
    let previous = input["previous"].as_array().cloned().unwrap_or_default();
    if input.get("tool").is_some() {
        return Ok(task_list::task_list_tool(max_tasks));
    }
    if let Some(messages) = input["messages"].as_array() {
        return run_model(messages, &previous, llm);
    }
    let arguments = input["arguments"].as_str().ok_or("input.arguments must be a string")?;
    task_list::task_list(arguments, &previous, max_tasks)
}
