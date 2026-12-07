// Test driver: applies a list of operations under $WORKDIR, returns each one's return value.
//
// Ops: begin, before_write, write and delete (the agent's edit tool: before_write,
// then change the file), shell_write, shell_remove and shell_link (changes the checkpoints
// never see: a file written, a folder removed, a file or folder replaced by a symbolic link), rewind, list.
// A failing op records {"error": ...} and the next op runs.

use serde_json::{json, Value};
use std::fs;
use std::path::Path;

// The model: (messages, tools) -> reply. Unused here.
type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

#[path = "../checkpoints.rs"]
mod checkpoints;

fn apply(op: &Value, root: &str, store: &str, cap: usize) -> Result<Value, String> {
    let kind = op["op"].as_str().unwrap_or("");
    let id = op["id"].as_str().unwrap_or("");
    let path = op["path"].as_str().unwrap_or("");
    match kind {
        "begin" => {
            let message_index = op["message_index"].as_u64().unwrap_or(0) as usize;
            return Ok(json!(checkpoints::begin(store, id, message_index, cap)?));
        }
        "before_write" => return Ok(json!(checkpoints::before_write(store, root, path)?)),
        "list" => return checkpoints::list_checkpoints(store),
        "rewind" => return checkpoints::rewind(store, root, id, op["messages"].as_array().map(|m| m.as_slice())),
        _ => {}
    }
    let mut saved = Value::Null;
    if kind == "write" || kind == "delete" {
        saved = json!(checkpoints::before_write(store, root, path)?);
    }
    let full = Path::new(root).join(path);
    let done = if kind == "shell_link" {
        let target = op["target"].as_str().unwrap_or("");
        let removed = if full.is_dir() { fs::remove_dir_all(&full) } else { fs::remove_file(&full) };
        removed.and_then(|_| std::os::unix::fs::symlink(target, &full))
    } else if kind == "shell_remove" {
        fs::remove_dir_all(&full)
    } else if kind == "delete" {
        fs::remove_file(&full)
    } else {
        let parent = full.parent().unwrap_or(Path::new(root));
        fs::create_dir_all(parent).and_then(|_| fs::write(&full, op["content"].as_str().unwrap_or("")))
    };
    done.map_err(|e| e.to_string())?;
    Ok(saved)
}

pub fn run(
    input: &Value,
    _llm: Llm,
) -> Result<Value, String> {
    let root = input["root"].as_str().ok_or("input.root must be a string")?;
    let store = input["store"].as_str().ok_or("input.store must be a string")?;
    let cap = input["max_checkpoints"].as_u64().unwrap_or(100) as usize;
    let ops = input["ops"].as_array().ok_or("input.ops must be a list")?;
    let mut results = Vec::new();
    for op in ops {
        match apply(op, root, store, cap) {
            Ok(value) => results.push(value),
            Err(error) => results.push(json!({ "error": error })),
        }
    }
    Ok(Value::Array(results))
}
