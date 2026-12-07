// Test driver: reads a scenario input, runs each check, returns the verdicts.
// `arguments` is the JSON string a model would send; an object is written out as compact JSON.

use serde_json::Value;

#[path = "../permission_rules.rs"]
mod permission_rules;

// The model: (messages, tools) -> reply. This function does not call it.
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

pub fn run(input: &Value, _llm: Llm) -> Result<Value, String> {
    let checks = input["checks"].as_array().ok_or("input.checks must be a list")?;
    let default = input["default"].as_str().unwrap_or("ask");
    let fields = input.get("fields").filter(|f| !f.is_null());
    let root = input["root"].as_str().unwrap_or("");
    let mut verdicts = Vec::new();
    for check in checks {
        let tool = check["tool"].as_str().unwrap_or("");
        let arguments = match &check["arguments"] {
            Value::String(text) => text.clone(),
            other => serde_json::to_string(other).map_err(|e| e.to_string())?,
        };
        verdicts.push(permission_rules::check_permission(tool, &arguments, &input["rules"], default, fields, root)?);
    }
    Ok(Value::Array(verdicts))
}
