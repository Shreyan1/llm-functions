// Test driver: reads a scenario input, calls read_and_search, returns the result.
//
// Three kinds of input:
//   {tool: true}                                      the three tool definitions
//   {name, arguments, root?, max_lines?, ...}         run one tool call (no model)
//   {messages}                                        give the model the tools and run its calls, for at most
//                                                     four rounds, until it answers in text
// "write_bytes" writes raw bytes first, for files that are not valid UTF-8.

use serde_json::{json, Value};

#[path = "../read_and_search.rs"]
mod read_and_search;
use read_and_search::{read_and_search_tools, Limits, LIMITS};

// The model: (messages, tools) -> reply.
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

fn run_model(start: &[Value], llm: Llm) -> Result<Value, String> {
    let mut messages = start.to_vec();
    let mut calls: Vec<String> = Vec::new();
    for round_number in 1..=4 {
        let message = llm(&messages, &read_and_search_tools())?["message"].clone();
        let tool_calls = message["tool_calls"].as_array().cloned().unwrap_or_default();
        if tool_calls.is_empty() {
            let answer = message["content"].as_str().unwrap_or("");
            return Ok(json!({"rounds": round_number, "calls": calls, "answer": answer}));
        }
        messages.push(message.clone());
        for call in &tool_calls {
            let name = call["function"]["name"].as_str().unwrap_or("");
            let arguments = call["function"]["arguments"].as_str().unwrap_or("");
            calls.push(name.to_string());
            // The error text is written for the model, so it goes back as the tool result.
            let text = read_and_search::read_and_search(name, arguments, ".", &LIMITS).unwrap_or_else(|e| e);
            messages.push(json!({"role": "tool", "tool_call_id": call["id"], "content": text}));
        }
    }
    Ok(json!({"rounds": 4, "calls": calls, "failed": "the model did not answer within four rounds"}))
}

pub fn run(input: &Value, llm: Llm) -> Result<Value, String> {
    if let Some(files) = input["write_bytes"].as_object() {
        for (name, values) in files {
            let to_byte = |v: &Value| v.as_u64().unwrap_or(0) as u8;
            let bytes: Vec<u8> = values.as_array().map(|a| a.iter().map(to_byte).collect()).unwrap_or_default();
            std::fs::write(name, bytes).map_err(|e| e.to_string())?;
        }
    }
    if input.get("tool").is_some() {
        return Ok(json!(read_and_search_tools()));
    }
    if let Some(messages) = input["messages"].as_array() {
        return run_model(messages, llm);
    }
    let limit = |key: &str, default: usize| input[key].as_u64().map_or(default, |n| n as usize);
    let limits = Limits { max_lines: limit("max_lines", LIMITS.max_lines),
        max_bytes: limit("max_bytes", LIMITS.max_bytes), max_results: limit("max_results", LIMITS.max_results),
        max_files: limit("max_files", LIMITS.max_files) };
    let name = input["name"].as_str().ok_or("input.name must be a string")?;
    let arguments = input["arguments"].as_str().ok_or("input.arguments must be a string")?;
    let root = input["root"].as_str().unwrap_or(".");
    Ok(json!(read_and_search::read_and_search(name, arguments, root, &limits)?))
}
