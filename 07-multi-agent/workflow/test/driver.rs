// Test driver: reads a scenario input, runs workflow with each step as a real subagent, returns the result.
//
// Input: {steps, tools, fake_files, max_steps?, max_carry_chars?, max_turns?, blank_step?}
// Each step runs as 07-multi-agent/subagent with fake tools; a subagent that gives no answer fails the step.

use serde_json::{json, Value};

#[path = "../workflow.rs"]
mod workflow;

#[path = "../../subagent/subagent.rs"]
mod subagent;

// The model: (messages, tools) -> reply.
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

pub fn run(input: &Value, llm: Llm) -> Result<Value, String> {
    let steps = input["steps"].as_array().ok_or("input.steps must be a list")?;
    let tools = input["tools"].as_array().cloned().unwrap_or_default();
    let fake_files = input["fake_files"].clone();
    let max_turns = input["max_turns"].as_u64().unwrap_or(4) as usize;
    let blank_step = input["blank_step"].as_str();

    // read_file looks the path up in fake_files.
    let run_tools = |message: &Value| -> Result<Vec<Value>, String> {
        let mut results = Vec::new();
        for call in message["tool_calls"].as_array().cloned().unwrap_or_default() {
            let values: Value = serde_json::from_str(call["function"]["arguments"].as_str().unwrap_or(""))
                .unwrap_or(Value::Null);
            let text = values["path"].as_str().and_then(|p| fake_files.get(p)).and_then(|t| t.as_str());
            let content = text.unwrap_or("error: no such file");
            results.push(json!({"role": "tool", "tool_call_id": call["id"], "content": content}));
        }
        Ok(results)
    };
    let run_step = |name: &str, task: &str| -> Result<String, String> {
        if Some(name) == blank_step {
            return Ok("  ".to_string()); // a runner that returns only whitespace
        }
        let tool = subagent::subagent_tool(&[]);
        let key = tool["function"]["parameters"]["required"][0].as_str().unwrap_or("task"); // the argument it asks for
        let arguments = json!({key: task}).to_string();
        let out = subagent::subagent(&arguments, llm, &tools, &run_tools, subagent::SYSTEM, max_turns, 4000)?;
        let text = out["text"].as_str().unwrap_or("").to_string();
        if out["stop_reason"] != "done" && out["stop_reason"] != "max_turns" {
            return Err(text);
        }
        Ok(text)
    };
    let max_steps = input["max_steps"].as_u64().unwrap_or(10) as usize;
    let max_carry_chars = input["max_carry_chars"].as_u64().unwrap_or(4000) as usize;
    workflow::workflow(steps, &run_step, max_steps, max_carry_chars)
}
