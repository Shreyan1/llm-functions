// Test driver: maps a level to request fields; with "messages", also sends one request with those fields
// merged in (to the fake model, or a real one), and checks the reply with check_reply.

use serde_json::{json, Value};
use std::cell::Cell; // rule: allow R9 because the client's normalise counts invented tool-call ids in a Cell

#[path = "../effort.rs"]
mod effort;

// the model: (messages, tools) -> reply; not used, the request is sent here with the fields merged in
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

// The client sends a fixed body, so the driver posts its own with the fields merged in.
fn send(messages: &Value, fields: &Value) -> Result<Value, String> {
    let var = |name: &str, default: &str| std::env::var(name).unwrap_or_else(|_| default.to_string());
    let url = format!("{}/chat/completions", var("LLM_BASE_URL", "http://localhost:8080/v1").trim_end_matches('/'));
    let mut body = json!({"model": var("LLM_MODEL", "local"), "messages": messages, "temperature": 0, "stream": false});
    for (key, value) in fields.as_object().ok_or("driver: fields must be an object")? {
        body[key] = value.clone();
    }
    let response = ureq::post(&url).set("Content-Type", "application/json").send_string(&body.to_string())
        .map_err(|e| format!("driver: {e}"))?;
    let data: Value = serde_json::from_str(&response.into_string().map_err(|e| format!("driver: {e}"))?)
        .map_err(|e| format!("driver: {e}"))?;
    // rule: allow R9 because the client's normalise counts invented tool-call ids in a Cell
    crate::llm::normalise(&data, &Cell::new(0))
}

pub fn run(input: &Value, _llm: Llm) -> Result<Value, String> {
    let max_output = input["max_output"].as_u64().ok_or("driver: max_output must be a whole number")?;
    let settings = effort::effort(
        input["level"].as_str().unwrap_or(""),
        input["server"].as_str().unwrap_or(""),
        max_output,
        input["answer_tokens"].as_u64().unwrap_or(1024),
        input["thinking_mode"].as_str().unwrap_or("optional"),
    )?;
    if input["messages"].is_null() {
        return Ok(json!({ "settings": settings }));
    }
    let reply = send(&input["messages"], &settings["fields"])?;
    effort::check_reply(&reply)?;
    Ok(json!({ "settings": settings, "reply": reply }))
}
