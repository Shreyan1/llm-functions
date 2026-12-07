// Test driver: reads a scenario input and returns the result.
// "fn" picks the call. Only "compare" uses the model (one call); the scripted
// scenarios use the other three and never touch it.

use serde_json::{json, Value};

#[path = "../token_count.rs"]
mod token_count;

// the model: (messages, tools) -> reply
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

pub fn run(
    input: &Value,
    llm: Llm,
) -> Result<Value, String> {
    let empty: Vec<Value> = Vec::new();
    let messages = input["messages"].as_array().unwrap_or(&empty);
    let tools = input["tools"].as_array().unwrap_or(&empty);
    // a present but non-integer calibration (such as true) becomes 0 and is rejected
    let calibration =
        if input["calibration"].is_null() { None } else { Some(input["calibration"].as_i64().unwrap_or(0)) };
    match input["fn"].as_str().unwrap_or("") {
        "count" => Ok(json!(token_count::count_tokens(messages, tools, calibration)?)),
        "calibrate" => {
            let estimated = input["estimated"].as_i64().unwrap_or(0);
            let reported = input["reported"].as_i64().unwrap_or(0);
            Ok(json!(token_count::calibrate(estimated, reported)?))
        }
        "report" => {
            let window = input["context_window"].as_i64().unwrap_or(0);
            let sent = input["usage_messages"].as_u64().unwrap_or(0) as usize;
            token_count::context_report(messages, tools, window, input.get("usage"), calibration, sent)
        }
        "compare" => {
            let reply = llm(messages, tools)?;
            let estimate = token_count::count_tokens(messages, tools, None)?;
            let reported = reply["usage"]["prompt_tokens"].as_i64().unwrap_or(0);
            let within = reported > 0 && estimate * 3 >= reported && estimate <= reported * 3;
            Ok(json!({"estimate": estimate, "reported": reported, "within_factor": within}))
        }
        other => Err(format!("unknown fn {}", other)),
    }
}
