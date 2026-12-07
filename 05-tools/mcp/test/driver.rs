// Test driver: reads a scenario input, connects to the scripted MCP server, calls its tools, returns the result.
//
// Two kinds of input. "plan" tells test/mcp_server.py how to behave (see that file), so no real server is needed.
//   {plan, server?, command?, env?, timeout?, max_line_bytes?, max_chars?, calls?}
//       connect, run each call {name, arguments} in turn, close; report the tools, results and how it closed
//   {plan, task}   give the model the server's tools and a task; run its calls for up to four rounds

use serde_json::{json, Value};
use std::path::Path;

#[path = "../mcp.rs"]
mod mcp;

// The model: (messages, tools) -> reply.
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

const SYSTEM: &str = "You are a helpful assistant. Use the tools to look things up. Answer in one short sentence.";

/// One call: {text} or {failed} with the error text, which is written for the model.
fn call_tool(session: &mut mcp::Session, name: &str, arguments: &str, max_chars: usize) -> Value {
    match mcp::mcp_call(session, name, arguments, max_chars) {
        Ok(text) => json!({"text": text}),
        Err(text) => json!({"failed": text}),
    }
}

fn run_live(task: &str, session: &mut mcp::Session, llm: Llm) -> Result<Value, String> {
    let mut messages = vec![json!({"role": "system", "content": SYSTEM}), json!({"role": "user", "content": task})];
    let mut called: Vec<String> = Vec::new();
    for _ in 0..4 {
        let message = llm(&messages, &session.tools)?["message"].clone();
        let calls = message["tool_calls"].as_array().cloned().unwrap_or_default();
        if calls.is_empty() {
            return Ok(json!({"answer": message["content"], "called": called}));
        }
        messages.push(message);
        for call in &calls {
            let name = call["function"]["name"].as_str().unwrap_or("");
            called.push(name.to_string());
            let outcome = call_tool(session, name, call["function"]["arguments"].as_str().unwrap_or(""), 10000);
            let text = outcome.get("text").or(outcome.get("failed")).cloned().unwrap_or(json!(""));
            messages.push(json!({"role": "tool", "tool_call_id": call["id"], "content": text}));
        }
    }
    Ok(json!({"answer": "", "called": called}))
}

pub fn run(input: &Value, llm: Llm) -> Result<Value, String> {
    let server = Path::new(file!()).with_file_name("mcp_server.py").to_string_lossy().to_string();
    let plan = input.get("plan").cloned().unwrap_or(json!({})).to_string();
    let command: Vec<String> = match input["command"].as_array() {
        Some(list) => list.iter().map(|c| c.as_str().unwrap_or("").to_string()).collect(),
        None => vec!["python3".to_string(), server, plan],
    };
    let command: Vec<&str> = command.iter().map(|c| c.as_str()).collect();
    let env: Vec<(&str, &str)> = input["env"].as_object()
        .map(|m| m.iter().map(|(k, v)| (k.as_str(), v.as_str().unwrap_or(""))).collect()).unwrap_or_default();
    let name = input["server"].as_str().unwrap_or("demo");
    let timeout = input["timeout"].as_u64().unwrap_or(10);
    let max_line_bytes = input["max_line_bytes"].as_u64().unwrap_or(mcp::MAX_LINE_BYTES as u64) as usize;
    let mut session = mcp::mcp_connect(name, &command, &env, timeout, max_line_bytes)?;
    let mut result = match input["task"].as_str() {
        Some(task) => run_live(task, &mut session, llm)?,
        None => {
            let max_chars = input["max_chars"].as_u64().unwrap_or(10000) as usize;
            let calls = input["calls"].as_array().cloned().unwrap_or_default();
            let results: Vec<Value> = calls.iter().map(|c| call_tool(&mut session, c["name"].as_str().unwrap_or(""),
                c["arguments"].as_str().unwrap_or(""), max_chars)).collect();
            json!({"version": session.version, "tools": session.tools, "skipped": session.skipped, "results": results})
        }
    };
    result["closed"] = json!(mcp::mcp_close(&mut session));
    Ok(result)
}
