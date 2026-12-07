// Test driver: reads a scenario input, calls classify_action, returns the verdict.
// `arguments` is the JSON string a model would send; an object is written out as compact JSON.

use serde_json::Value;

#[path = "../action_classifier.rs"]
mod action_classifier;

// the model: (messages, tools) -> reply
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

pub fn run(input: &Value, llm: Llm) -> Result<Value, String> {
    let messages = input["messages"].as_array().ok_or("input.messages must be a list")?;
    let tool = input["tool"].as_str().unwrap_or("");
    let arguments = match &input["arguments"] {
        Value::String(text) => text.clone(),
        other => serde_json::to_string(other).map_err(|e| e.to_string())?,
    };
    action_classifier::classify_action(messages, tool, &arguments, llm)
}
