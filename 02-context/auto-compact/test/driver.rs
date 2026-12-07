// Test driver: reads a scenario input, calls auto_compact with the real compact, returns the result.

use compact::Llm;
use serde_json::Value;

#[path = "../auto_compact.rs"]
mod auto_compact;
#[path = "../../compact/compact.rs"]
mod compact;

pub fn run(input: &Value, llm: Llm) -> Result<Value, String> {
    let messages = input["messages"].as_array().ok_or("input.messages must be a list")?;
    let context_window =
        input["context_window"].as_u64().ok_or("input.context_window must be a number")? as usize;
    let reserve_output = input["reserve_output"].as_u64().unwrap_or(2048) as usize;
    let trigger_tokens = input["trigger_tokens"].as_u64().map(|t| t as usize);
    let usage = input.get("usage").filter(|u| !u.is_null());
    let usage_messages = input["usage_messages"].as_u64().unwrap_or(0) as usize;
    let compact_fn = |m: &[Value], keep_last: usize| compact::compact(m, llm, "", keep_last, 2000);
    let (cw, ro, tt) = (context_window, reserve_output, trigger_tokens);
    auto_compact::auto_compact(messages, &compact_fn, cw, ro, tt, usage, usage_messages)
}
