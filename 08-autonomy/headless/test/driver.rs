// Test driver: reads a scenario input, runs headless around the real agent_loop with fake tools,
// a fake clock and a permission table, and returns the report and the events.

use headless::{Llm, Options, RunTools};
use serde_json::{json, Map, Value};
// rule: allow R9 because the Fn tool runner writes the fake files and the Fn clock and event sink count and collect
use std::cell::{Cell, RefCell};

#[path = "../../../01-loop/agent-loop/agent_loop.rs"]
mod agent_loop;
#[path = "../headless.rs"]
mod headless;

/// read_file and write_file work on the in-memory files.
// rule: allow R9 because the Fn tool runner writes the fake files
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
    // rule: allow R9 because the Fn tool runner writes the fake files
    let files = RefCell::new(input["fake_files"].as_object().cloned().unwrap_or_default());
    // rule: allow R9 because the Fn clock counts its readings
    let ticks = Cell::new(0u64);
    // rule: allow R9 because the Fn event sink collects the events
    let events: RefCell<Vec<Value>> = RefCell::new(vec![]);
    let crash_on = input["crash_on"].as_str();

    let run_tools = |message: &Value| -> Result<Vec<Value>, String> {
        let mut results = vec![];
        for c in message["tool_calls"].as_array().cloned().unwrap_or_default() {
            let name = c["function"]["name"].as_str().unwrap_or("");
            if Some(name) == crash_on {
                return Err(format!("fake runner crashed on {}", name));
            }
            let content = fake_tool(name, c["function"]["arguments"].as_str().unwrap_or(""), &files);
            results.push(json!({"role": "tool", "tool_call_id": c["id"], "content": content}));
        }
        Ok(results)
    };
    // Each reading is `tick` seconds after the one before, starting at 0.
    let tick = input["tick"].as_f64().unwrap_or(1.0);
    let clock = || {
        let now = ticks.get() as f64 * tick;
        ticks.set(ticks.get() + 1);
        now
    };
    let agent_max_turns = input["agent_max_turns"].as_u64().unwrap_or(100) as usize;
    let run_agent = |m: &[Value], llm: Llm, run: RunTools| -> Result<Value, String> {
        if input["broken_agent"] == true {
            return Ok(json!({"messages": m}));
        }
        agent_loop::agent_loop(m, llm, &tools, run, agent_max_turns, None)
    };
    let permission = |name: &str, _arguments: &str| -> Result<String, String> {
        Ok(input["permissions"][name].as_str().unwrap_or("ask").to_string())
    };
    let collect = |event: &Value| events.borrow_mut().push(event.clone());
    let options = Options {
        max_turns: input["max_turns"].as_u64().unwrap_or(50) as usize,
        max_seconds: input["max_seconds"].as_f64().unwrap_or(600.0),
        max_refusals: input["max_refusals"].as_u64().unwrap_or(3) as usize,
        on_event: if input["events"] == true { Some(&collect) } else { None },
    };
    let report = headless::headless(messages, &run_agent, llm, &run_tools, &permission, &clock, &options)?;
    Ok(json!({"report": report, "events": events.into_inner()}))
}
