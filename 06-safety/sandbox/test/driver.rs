// Test driver: reads a scenario input, calls sandbox_command or find_sandbox, returns the result.
//
// Two kinds of input:
//   {command, policy, platform, tool, shell?}   build the wrapped argument list (no sandbox needed)
//   {platform, search_path}                     look for the sandbox program in a search path

use serde_json::{json, Value};

#[path = "../sandbox.rs"]
mod sandbox;

// The model: (messages, tools) -> reply. This function does not call it.
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

pub fn run(input: &Value, _llm: Llm) -> Result<Value, String> {
    let platform = input["platform"].as_str().unwrap_or("");
    if let Some(search_path) = input["search_path"].as_str() {
        return Ok(json!({"tool": sandbox::find_sandbox(platform, search_path)?}));
    }
    let command = input["command"].as_str().ok_or("input.command must be a string")?;
    let tool = input["tool"].as_str().ok_or("input.tool must be a string")?;
    let shell = input["shell"].as_str().unwrap_or("/bin/bash");
    sandbox::sandbox_command(command, &input["policy"], platform, tool, shell)
}
