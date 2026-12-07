// Test driver: reads a scenario input, calls clear_tool_results, returns the result.
// With a "question" in the input it also asks the model that question about the
// cleared conversation (live cases only; scripted cases leave it out).

use serde_json::{json, Value};

#[path = "../clear_tool_results.rs"]
mod clear_tool_results;

// the model: (messages, tools) -> reply
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

fn size(messages: &[Value]) -> usize {
    messages.iter().map(|m| m["content"].as_str().unwrap_or("").chars().count()).sum()
}

pub fn run(input: &Value, llm: Llm) -> Result<Value, String> {
    let messages = input["messages"].as_array().ok_or("input.messages must be a list")?;
    let keep_recent = input["keep_recent"].as_u64().unwrap_or(3) as usize;
    let min_chars = input["min_chars"].as_u64().unwrap_or(200) as usize;
    let min_batch_chars = input["min_batch_chars"].as_u64().unwrap_or(2000) as usize;
    let exclude: Vec<String> = input["exclude_tools"]
        .as_array()
        .map(|a| a.iter().filter_map(|v| v.as_str().map(String::from)).collect())
        .unwrap_or_default();
    let mut result =
        clear_tool_results::clear_tool_results(messages, keep_recent, min_chars, min_batch_chars, &exclude, 80);
    if let Some(question) = input["question"].as_str() {
        let mut request: Vec<Value> = result["messages"].as_array().cloned().unwrap_or_default();
        request.push(json!({ "role": "user", "content": question }));
        result["request_chars_before"] = json!(size(messages) + question.chars().count());
        result["request_chars"] = json!(size(&request));
        let reply = llm(&request, &[])?;
        result["answer"] = json!(reply["message"]["content"].as_str().unwrap_or(""));
    }
    Ok(result)
}
