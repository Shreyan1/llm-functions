// Test driver: reads a scenario input, runs agent_loop with fake tools, returns the result.

use serde_json::{json, Value};

// The model: (messages, tools) -> reply.
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

#[path = "../agent_loop.rs"]
mod agent_loop;

/// read_file looks the path up in fake_files; add adds two integers.
fn fake_tool(name: &str, arguments: &str, fake_files: &Value) -> String {
    let values: Value = serde_json::from_str(arguments).unwrap_or(Value::Null);
    if !values.is_object() {
        return "error: arguments are not a JSON object".to_string();
    }
    if name == "read_file" {
        if let Some(path) = values["path"].as_str() {
            if let Some(text) = fake_files.get(path).and_then(|t| t.as_str()) {
                return text.to_string();
            }
        }
        return "error: no such file".to_string();
    }
    if name == "add" {
        if let (Some(a), Some(b)) = (values["a"].as_i64(), values["b"].as_i64()) {
            return (a + b).to_string();
        }
        return "error: a and b must be integers".to_string();
    }
    format!("error: unknown tool {}", name)
}

/// Replace every tool result except the latest ones with a short marker.
fn clear_old_tool_results(messages: Vec<Value>) -> Vec<Value> {
    let mut keep_from = messages.len();
    while keep_from > 0 && messages[keep_from - 1]["role"] == "tool" {
        keep_from -= 1;
    }
    let mut out = messages;
    for m in out.iter_mut().take(keep_from) {
        if m["role"] == "tool" {
            m["content"] = json!("[cleared]");
        }
    }
    out
}

pub fn run(input: &Value, llm: Llm) -> Result<Value, String> {
    let messages = input["messages"].as_array().ok_or("input.messages must be a list")?;
    let tools = input["tools"].as_array().cloned().unwrap_or_default();
    let max_turns = input["max_turns"].as_u64().unwrap_or(20) as usize;
    let fake_files = input["fake_files"].clone();
    let crash_on = input["crash_on"].as_str();
    let drop_last_result = input["drop_last_result"].as_bool().unwrap_or(false);

    let run_tools = |message: &Value| -> Result<Vec<Value>, String> {
        let mut results = Vec::new();
        for call in message["tool_calls"].as_array().cloned().unwrap_or_default() {
            let name = call["function"]["name"].as_str().unwrap_or("");
            if Some(name) == crash_on {
                return Err(format!("fake runner crashed on {}", name));
            }
            let arguments = call["function"]["arguments"].as_str().unwrap_or("");
            let content = fake_tool(name, arguments, &fake_files);
            results.push(json!({"role": "tool", "tool_call_id": call["id"], "content": content}));
        }
        if drop_last_result {
            results.pop();
        }
        Ok(results)
    };
    let hook: Option<agent_loop::BeforeTurn> = if input["before_turn"] == "clear_old_tool_results" {
        Some(&clear_old_tool_results)
    } else {
        None
    };
    agent_loop::agent_loop(messages, llm, &tools, &run_tools, max_turns, hook)
}
