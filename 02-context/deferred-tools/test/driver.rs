// Test driver: reads a scenario input, makes each call in turn, returns every result.
// Each call passes on the "loaded" names of the one before. `arguments` is the JSON string a model
// would send; an object is written out as compact JSON, and null means no call (the first request).

use serde_json::Value;

#[path = "../deferred_tools.rs"]
mod deferred_tools;

// The model: (messages, tools) -> reply. This function does not call it.
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

pub fn run(input: &Value, _llm: Llm) -> Result<Value, String> {
    let tools = input["tools"].as_array().ok_or("input.tools must be a list")?;
    let calls = input["calls"].as_array().ok_or("input.calls must be a list")?;
    let strings = |v: &Value| -> Vec<String> {
        v.as_array().into_iter().flatten().filter_map(Value::as_str).map(String::from).collect()
    };
    let keep = strings(&input["keep"]);
    let mut loaded = strings(&input["loaded"]);
    let max_loaded = input["max_loaded"].as_u64().unwrap_or(10) as usize;
    let max_results = input["max_results"].as_u64().unwrap_or(5) as usize;
    let mut results = Vec::new();
    for call in calls {
        let text = match call {
            Value::Null => None,
            Value::String(text) => Some(text.clone()),
            other => Some(serde_json::to_string(other).map_err(|e| e.to_string())?),
        };
        let state = deferred_tools::deferred_tools(tools, &loaded, text.as_deref(), &keep, max_loaded, max_results)?;
        loaded = strings(&state["loaded"]);
        results.push(state);
    }
    Ok(Value::Array(results))
}
