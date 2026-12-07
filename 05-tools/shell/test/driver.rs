// Test driver: reads a scenario input, calls shell, returns the result.
//
// Two kinds of input:
//   {command, cwd?, timeout?, max_bytes?, pid_file?}   call shell directly (no model)
//   {task}                                             give the model the tool and a task; run its
//                                                      calls for up to four rounds
// "pid_file": the command wrote a process id there; report whether that process is still alive, then delete it.

use serde_json::{json, Value};
use std::process::{Command, Stdio};

#[path = "../shell.rs"]
mod shell;

// The model: (messages, tools) -> reply.
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

const SYSTEM: &str = "You are a coding assistant. Use the shell tool to run commands. Answer in one short sentence.";
const BAD_ARGUMENTS: &str = "shell: the arguments must be a JSON object with the string command.";
const BAD_TIMEOUT: &str = "shell: timeout must be a whole number of seconds, at least 1.";

/// Run one tool call and return the text for the model, including an error's text.
fn apply_call(call: &Value) -> String {
    let arguments = call["function"]["arguments"].as_str().unwrap_or("");
    let args: Value = match serde_json::from_str(arguments) {
        Ok(value) => value,
        Err(_) => return BAD_ARGUMENTS.to_string(),
    };
    let command = match args["command"].as_str() {
        Some(command) if args.is_object() => command,
        _ => return BAD_ARGUMENTS.to_string(),
    };
    // Rust's u64 cannot hold "30" or 2.5, so the check the other languages leave to shell happens here.
    let timeout = match args.get("timeout") {
        None => shell::DEFAULT_TIMEOUT,
        Some(value) => match value.as_u64() {
            Some(seconds) => seconds,
            None => return BAD_TIMEOUT.to_string(),
        },
    };
    match shell::shell(command, ".", timeout, shell::DEFAULT_MAX_BYTES, "bash") {
        Ok(text) => text,
        Err(text) => text,
    }
}

fn run_live(task: &str, llm: Llm) -> Result<Value, String> {
    let mut messages = vec![json!({"role": "system", "content": SYSTEM}), json!({"role": "user", "content": task})];
    let mut results: Vec<String> = Vec::new();
    for _ in 0..4 {
        let reply = llm(&messages, &[shell::shell_tool()])?;
        let message = reply["message"].clone();
        let calls = message["tool_calls"].as_array().cloned().unwrap_or_default();
        if calls.is_empty() {
            return Ok(json!({"answer": message["content"], "tool_results": results}));
        }
        messages.push(message);
        for call in &calls {
            let text = apply_call(call);
            messages.push(json!({"role": "tool", "tool_call_id": call["id"], "content": text}));
            results.push(text);
        }
    }
    Ok(json!({"answer": "", "tool_results": results}))
}

/// Poll for up to two seconds: a stopped process may take a moment to be reaped.
fn still_alive(pid_file: &str) -> Result<bool, String> {
    let pid = std::fs::read_to_string(pid_file).map_err(|e| e.to_string())?.trim().to_string();
    std::fs::remove_file(pid_file).map_err(|e| e.to_string())?;
    for _ in 0..40 {
        let status = Command::new("kill").args(["-0", &pid]).stderr(Stdio::null()).status();
        if !status.map_err(|e| e.to_string())?.success() {
            return Ok(false);
        }
        std::thread::sleep(std::time::Duration::from_millis(50));
    }
    Ok(true)
}

pub fn run(input: &Value, llm: Llm) -> Result<Value, String> {
    if let Some(task) = input["task"].as_str() {
        return run_live(task, llm);
    }
    let command = input["command"].as_str().ok_or("input.command must be a string")?;
    let cwd = input["cwd"].as_str().unwrap_or(".");
    let timeout = input["timeout"].as_u64().unwrap_or(shell::DEFAULT_TIMEOUT);
    let max_bytes = input["max_bytes"].as_u64().unwrap_or(10000) as usize;
    let mut result = json!({"text": shell::shell(command, cwd, timeout, max_bytes, "bash")?});
    if let Some(pid_file) = input["pid_file"].as_str() {
        result["left_alive"] = json!(still_alive(pid_file)?);
    }
    Ok(result)
}
