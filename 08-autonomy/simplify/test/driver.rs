// Test driver: reads a scenario input, calls simplify, returns the result.

use serde_json::Value;
use std::collections::BTreeMap;

#[path = "../simplify.rs"]
mod simplify;

// the model: (messages, tools) -> reply
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

pub fn run(input: &Value, llm: Llm) -> Result<Value, String> {
    let diff = input["diff"].as_str().ok_or("input.diff must be a string")?;
    let mut files = BTreeMap::new();
    for (path, text) in input["files"].as_object().into_iter().flatten() {
        files.insert(path.clone(), text.as_str().ok_or("input.files values must be strings")?.to_string());
    }
    let number = |key: &str, default: u64| input[key].as_u64().unwrap_or(default) as usize;
    simplify::simplify(diff, &files, llm, number("max_edits", 5), number("max_chars", 24000),
                       number("max_reply_chars", 16000))
}
