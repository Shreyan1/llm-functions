// Test driver: reads a scenario input, runs each check, returns the outcomes.
// A check without a "verdict" gets one from check_permission (06-safety/permission-rules) with input "rules".
// `arguments` is the JSON string a model would send; an object is written out as compact JSON.

use serde_json::{json, Value};

#[path = "../approval_modes.rs"]
mod approval_modes;
#[path = "../../permission-rules/permission_rules.rs"]
mod permission_rules;

// The model: (messages, tools) -> reply. This function does not call it.
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

pub fn run(input: &Value, _llm: Llm) -> Result<Value, String> {
    let checks = input["checks"].as_array().ok_or("input.checks must be a list")?;
    let root = input["root"].as_str().unwrap_or("");
    let rules = input.get("rules").cloned().unwrap_or_else(|| json!({}));
    let kinds = input.get("kinds").filter(|k| !k.is_null());
    let hard_deny = input.get("hard_deny").filter(|h| !h.is_null());
    let mut outcomes = Vec::new();
    for check in checks {
        let tool = check["tool"].as_str().unwrap_or("");
        let arguments = match &check["arguments"] {
            Value::String(text) => text.clone(),
            other => serde_json::to_string(other).map_err(|e| e.to_string())?,
        };
        let verdict = match check.get("verdict") {
            Some(verdict) => verdict.clone(),
            None => permission_rules::check_permission(tool, &arguments, &rules, "ask", None, root)?,
        };
        let mode = check["mode"].as_str().or(input["mode"].as_str()).unwrap_or("");
        outcomes.push(approval_modes::apply_mode(mode, tool, &arguments, &verdict, kinds, hard_deny, root)?);
    }
    Ok(Value::Array(outcomes))
}
