// Test driver: reads a scenario input, calls edit_file, returns the result.
//
// Two kinds of input:
//   {path, old, new, replace_all?, root?}   call edit_file directly (no model)
//   {path, task}                            give the model the file and the tool, apply its
//                                           call; on an error, feed it back once (one retry round)
// "write_bytes" writes raw bytes first, for files that are not valid UTF-8.
// "mode" (octal text) sets the file's permissions first, and the result then reports them after the edit.

use serde_json::{json, Value};
use std::os::unix::fs::PermissionsExt;
use std::path::Path;

#[path = "../edit_file.rs"]
mod edit_file;

// The model: (messages, tools) -> reply.
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

const SYSTEM: &str = "You are a coding assistant. You change files only by calling the edit_file tool.";
const BAD_ARGUMENTS: &str =
    "edit_file: the arguments must be a JSON object with the strings path, old_text and new_text.";

/// Run one tool call. Returns (ok, text for the model).
fn apply_call(call: &Value) -> (bool, String) {
    let arguments = call["function"]["arguments"].as_str().unwrap_or("");
    let args: Value = match serde_json::from_str(arguments) {
        Ok(value) => value,
        Err(_) => return (false, BAD_ARGUMENTS.to_string()),
    };
    let (path, old, new) = match (args["path"].as_str(), args["old_text"].as_str(), args["new_text"].as_str()) {
        (Some(p), Some(o), Some(n)) if args.is_object() => (p, o, n),
        _ => return (false, BAD_ARGUMENTS.to_string()),
    };
    match edit_file::edit_file(path, old, new, args["replace_all"].as_bool().unwrap_or(false), ".") {
        Ok(text) => (true, text),
        Err(text) => (false, text),
    }
}

fn run_live(input: &Value, llm: Llm) -> Result<Value, String> {
    let path = input["path"].as_str().ok_or("input.path must be a string")?;
    let task = input["task"].as_str().ok_or("input.task must be a string")?;
    let content = std::fs::read_to_string(path).map_err(|e| e.to_string())?;
    let mut messages = vec![
        json!({"role": "system", "content": SYSTEM}),
        json!({"role": "user", "content": format!("Here is the file {}:\n\n```\n{}```\n\n{}", path, content, task)}),
    ];
    let mut outcome = "the model did not call edit_file".to_string();
    for round_number in 1..=2 {
        // the first attempt plus at most one retry
        let reply = llm(&messages, &[edit_file::edit_file_tool()])?;
        let message = reply["message"].clone();
        let calls = message["tool_calls"].as_array().cloned().unwrap_or_default();
        if calls.is_empty() {
            return Ok(json!({"rounds": round_number, "failed": "the model did not call edit_file"}));
        }
        let (ok, text) = apply_call(&calls[0]);
        outcome = text;
        if ok {
            return Ok(json!({"rounds": round_number, "message": outcome}));
        }
        // Keep only the call we answered, so every tool call has its result.
        let mut answered = message.clone();
        answered["tool_calls"] = json!([calls[0].clone()]);
        messages.push(answered);
        messages.push(json!({"role": "tool", "tool_call_id": calls[0]["id"], "content": outcome}));
    }
    Ok(json!({"rounds": 2, "failed": outcome}))
}

pub fn run(input: &Value, llm: Llm) -> Result<Value, String> {
    if let Some(files) = input["write_bytes"].as_object() {
        for (name, values) in files {
            let to_byte = |v: &Value| v.as_u64().unwrap_or(0) as u8;
            let bytes: Vec<u8> = values.as_array().map(|a| a.iter().map(to_byte).collect()).unwrap_or_default();
            std::fs::write(name, bytes).map_err(|e| e.to_string())?;
        }
    }
    let root = input["root"].as_str().unwrap_or(".");
    let path = input["path"].as_str().ok_or("input.path must be a string")?;
    let mode = input["mode"].as_str().map(|m| u32::from_str_radix(m, 8).unwrap_or(0o644));
    if let Some(mode) = mode {
        let permissions = std::fs::Permissions::from_mode(mode);
        std::fs::set_permissions(Path::new(root).join(path), permissions).map_err(|e| e.to_string())?;
    }
    let mut result = if input.get("task").is_some() {
        run_live(input, llm)?
    } else {
        let old = input["old"].as_str().ok_or("input.old must be a string")?;
        let new = input["new"].as_str().ok_or("input.new must be a string")?;
        let replace_all = input["replace_all"].as_bool().unwrap_or(false);
        json!({"message": edit_file::edit_file(path, old, new, replace_all, root)?})
    };
    // Rust does not translate newlines, so "\r\n" shows in the result.
    let file = std::fs::read_to_string(Path::new(root).join(path)).map_err(|e| e.to_string())?;
    result["file"] = json!(file);
    if mode.is_some() {
        let after = std::fs::metadata(Path::new(root).join(path)).map_err(|e| e.to_string())?;
        result["mode"] = json!(format!("{:o}", after.permissions().mode() & 0o777));
    }
    Ok(result)
}
