// Test driver: reads a scenario input, calls suggest_rules, returns the result.
// The existing rules are checked with check_permission from 06-safety/permission-rules.

use serde_json::{json, Value};

#[path = "../suggest_rules.rs"]
mod suggest_rules;
#[path = "../../permission-rules/permission_rules.rs"]
mod permission_rules;

// The model: (messages, tools) -> reply. This function does not call it.
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

pub fn run(input: &Value, _llm: Llm) -> Result<Value, String> {
    let root = input["root"].as_str().unwrap_or("");
    let rules = input.get("rules").cloned().unwrap_or_else(|| json!({}));
    let check =
        |name: &str, arguments: &str| permission_rules::check_permission(name, arguments, &rules, "ask", None, root);
    let number =
        |key: &str, default: u64| usize::try_from(input[key].as_u64().unwrap_or(default)).unwrap_or(usize::MAX);
    suggest_rules::suggest_rules(&input["sessions"], &check, root, number("min_count", 3), number("min_sessions", 2),
        number("max_sessions", 50), number("max_bytes", 2_000_000))
}
