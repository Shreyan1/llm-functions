// Test driver: reads a scenario input, calls session_title or rename_title, returns the result.

use serde_json::{json, Value};

#[path = "../session_title.rs"]
mod session_title;

// the model: (messages, tools) -> reply
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

pub fn run(
    input: &Value,
    llm: Llm,
) -> Result<Value, String> {
    let max_chars = input["max_chars"].as_u64().unwrap_or(50) as usize;
    if input["op"] == "rename" {
        let text = input["text"].as_str().ok_or("input.text must be a string")?;
        return Ok(json!(session_title::rename_title(text, max_chars)?));
    }
    let request = input["request"].as_str().ok_or("input.request must be a string")?;
    let first_reply = input["first_reply"].as_str().unwrap_or("");
    let max_words = input["max_words"].as_u64().unwrap_or(6) as usize;
    session_title::session_title(request, llm, first_reply, max_words, max_chars)
}
