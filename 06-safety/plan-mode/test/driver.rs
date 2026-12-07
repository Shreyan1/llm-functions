// Test driver: reads a scenario input, handles each event in turn, returns every result.
// Each event passes on the state of the one before. An event is null (no event), {"call": tool call}
// or {"approve": bool, "feedback"?}. A call's arguments written as an object are sent as compact JSON.

use serde_json::Value;

#[path = "../plan_mode.rs"]
mod plan_mode;

// The model: (messages, tools) -> reply. This function does not call it.
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

pub fn run(input: &Value, _llm: Llm) -> Result<Value, String> {
    let tools = input["tools"].as_array().ok_or("input.tools must be a list")?;
    let events = input["events"].as_array().ok_or("input.events must be a list")?;
    let read_only: Vec<String> =
        input["read_only"].as_array().into_iter().flatten().filter_map(Value::as_str).map(String::from).collect();
    let max_plan_chars = input["max_plan_chars"].as_u64().unwrap_or(8000) as usize;
    let mut state = input["state"].clone();
    let mut results = Vec::new();
    for event in events {
        let mut call = event.get("call").cloned();
        if let Some(c) = call.as_mut() {
            let given = &c["function"]["arguments"];
            if !given.is_string() && !given.is_null() {
                c["function"]["arguments"] = Value::String(serde_json::to_string(given).map_err(|e| e.to_string())?);
            }
        }
        let approve = event.get("approve").and_then(Value::as_bool);
        let feedback = event.get("feedback").and_then(Value::as_str).unwrap_or("");
        let r = plan_mode::plan_mode(&state, tools, &read_only, call.as_ref(), approve, feedback, max_plan_chars)?;
        state = r["state"].clone();
        results.push(r);
    }
    Ok(Value::Array(results))
}
