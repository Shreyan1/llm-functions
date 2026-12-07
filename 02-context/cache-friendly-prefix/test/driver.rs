// Test driver: reads a scenario input, calls prefix_report (and normalise_request), returns the result.
// With "normalise": true, both requests are normalised first and the normalised current request is
// also returned as compact JSON text, so the key order can be checked.

use serde_json::{json, Value};

#[path = "../cache_friendly_prefix.rs"]
mod cache_friendly_prefix;

// the model: (messages, tools) -> reply (not used: this function makes no model call)
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

pub fn run(input: &Value, _llm: Llm) -> Result<Value, String> {
    let (mut previous, mut current) = (input["previous"].clone(), input["current"].clone());
    let mut result = json!({});
    if input["normalise"].as_bool().unwrap_or(false) {
        previous = cache_friendly_prefix::normalise_request(&previous)?;
        current = cache_friendly_prefix::normalise_request(&current)?;
        result["current_json"] = json!(serde_json::to_string(&current).map_err(|e| e.to_string())?);
    }
    result["report"] = cache_friendly_prefix::prefix_report(&previous, &current)?;
    Ok(result)
}
