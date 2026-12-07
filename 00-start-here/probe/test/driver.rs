// Test driver: reads a scenario input, calls probe, returns the result.

use serde_json::Value;

#[path = "../probe.rs"]
mod probe;

pub fn run(_input: &Value, llm: probe::Llm) -> Result<Value, String> {
    Ok(probe::probe(llm))
}
