// Test driver: reads a scenario input, runs goal with the real agent_loop and a scripted check, returns the result.

use goal::Llm;
use serde_json::{json, Map, Value};
// rule: allow R9 because the agent's Fn tool runner writes the fake files and the check reads them
use std::cell::{Cell, RefCell};

#[path = "../../../01-loop/agent-loop/agent_loop.rs"]
mod agent_loop;
#[path = "../goal.rs"]
mod goal;

/// read_file and write_file work on the in-memory files.
// rule: allow R9 because the agent's Fn tool runner writes the fake files and the check reads them
fn fake_tool(name: &str, arguments: &str, files: &RefCell<Map<String, Value>>) -> String {
    let values: Value = serde_json::from_str(arguments).unwrap_or(Value::Null);
    let Some(path) = values["path"].as_str() else {
        return "error: arguments must be a JSON object with a path".to_string();
    };
    if name == "read_file" {
        return files.borrow().get(path).and_then(|t| t.as_str()).unwrap_or("error: no such file").to_string();
    }
    if let (true, Some(content)) = (name == "write_file", values["content"].as_str()) {
        files.borrow_mut().insert(path.to_string(), json!(content));
        return "ok".to_string();
    }
    "error: unknown tool or missing content".to_string()
}

pub fn run(input: &Value, llm: Llm) -> Result<Value, String> {
    let messages = input["messages"].as_array().ok_or("input.messages must be a list")?;
    let tools = input["tools"].as_array().cloned().unwrap_or_default();
    // rule: allow R9 because the agent's Fn tool runner writes the fake files and the check reads them
    let files = RefCell::new(input["fake_files"].as_object().cloned().unwrap_or_default());
    // rule: allow R9 because the check is Fn, so its count of scripted results needs a Cell
    let checks_done = Cell::new(0usize);

    let run_tools = |message: &Value| -> Result<Vec<Value>, String> {
        let calls = message["tool_calls"].as_array().cloned().unwrap_or_default();
        let content = |c: &Value| {
            let (name, arguments) = (c["function"]["name"].as_str(), c["function"]["arguments"].as_str());
            fake_tool(name.unwrap_or(""), arguments.unwrap_or(""), &files)
        };
        Ok(calls.iter().map(|c| json!({"role": "tool", "tool_call_id": c["id"], "content": content(c)})).collect())
    };
    let run_agent = |m: &[Value], turns_left: usize| -> Result<Value, String> {
        if input["broken_agent"] == true {
            return Ok(json!({"messages": m}));
        }
        agent_loop::agent_loop(m, llm, &tools, &run_tools, turns_left, None)
    };
    // A judge, a file check, or the next scripted result (the last one repeats).
    let check = |m: &[Value]| -> Result<Value, String> {
        if let Some(condition) = input["condition"].as_str() {
            return goal::judge(m, llm, condition);
        }
        if input["file_check"].is_object() {
            let path = input["file_check"]["path"].as_str().unwrap_or("");
            let want = input["file_check"]["want"].as_str().unwrap_or("");
            let Some(got) = files.borrow().get(path).and_then(|t| t.as_str()).map(|t| t.trim().to_string()) else {
                return Ok(json!({"met": false, "output": format!("{} does not exist.", path)}));
            };
            if got == want {
                return Ok(json!({"met": true, "output": format!("{} contains the right answer.", path)}));
            }
            return Ok(json!({"met": false, "output": format!("{} contains \"{}\", which is wrong.", path, got)}));
        }
        let checks = input["checks"].as_array().ok_or("input.checks must be a list")?;
        let result = &checks[checks_done.get().min(checks.len() - 1)];
        checks_done.set(checks_done.get() + 1);
        if let Some(error) = result["error"].as_str() {
            return Err(error.to_string());
        }
        Ok(result.clone())
    };
    let max_rounds = input["max_rounds"].as_u64().unwrap_or(5) as usize;
    let max_turns = input["max_turns"].as_u64().unwrap_or(100) as usize;
    goal::goal(messages, &run_agent, &check, max_rounds, max_turns)
}
