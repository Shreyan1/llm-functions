// Test driver: reads a scenario input, calls code_review, returns the review.
// A diff given as a list of lines is joined with "\n".

use serde_json::Value;

#[path = "../code_review.rs"]
mod code_review;

// the model: (messages, tools) -> reply
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

pub fn run(input: &Value, llm: Llm) -> Result<Value, String> {
    let diff = match &input["diff"] {
        Value::Array(lines) => lines.iter().map(|l| l.as_str().unwrap_or("")).collect::<Vec<_>>().join("\n"),
        other => other.as_str().unwrap_or("").to_string(),
    };
    let max_chunk_chars = input["max_chunk_chars"].as_u64().unwrap_or(12000) as usize;
    let max_findings = input["max_findings"].as_u64().unwrap_or(20) as usize;
    let verify = input["verify"].as_bool().unwrap_or(false);
    code_review::code_review(&diff, llm, max_chunk_chars, max_findings, verify)
}
