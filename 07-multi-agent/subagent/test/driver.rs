// Test driver: reads a scenario input, runs subagent with fake tools, returns the result.
//
// Two kinds of input:
//   {tool: true, tools}                                   the tool definition for the main model
//   {arguments, tools, fake_files, max_turns?, ...}       run the subagent on one call's arguments

use serde_json::{json, Value};

#[path = "../subagent.rs"]
mod subagent;

// The model: (messages, tools) -> reply.
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

/// read_file looks the path up in fake_files; add adds two integers; anything else is unknown.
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
    format!("error: the runner ran unknown tool {}", name)
}

pub fn run(input: &Value, llm: Llm) -> Result<Value, String> {
    let tools = input["tools"].as_array().cloned().unwrap_or_default();
    if input.get("tool").is_some() {
        return Ok(subagent::subagent_tool(&tools));
    }
    let arguments = input["arguments"].as_str().ok_or("input.arguments must be a string")?;
    let system = input["system"].as_str().unwrap_or(subagent::SYSTEM);
    let max_turns = input["max_turns"].as_u64().unwrap_or(10) as usize;
    let max_answer_chars = input["max_answer_chars"].as_u64().unwrap_or(4000) as usize;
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
    subagent::subagent(arguments, llm, &tools, &run_tools, system, max_turns, max_answer_chars)
}
