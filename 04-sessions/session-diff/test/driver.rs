// Test driver: writes any raw "bytes" files under $WORKDIR, calls session_diff, returns the result.
//
// "bytes": {"name": [0, 255, ...]} creates files that are not UTF-8, which scenario "files" cannot hold.

use serde_json::Value;
use std::collections::BTreeMap;
use std::fs;
use std::path::Path;

// The model: (messages, tools) -> reply. Unused here.
type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

#[path = "../session_diff.rs"]
mod session_diff;

pub fn run(
    input: &Value,
    _llm: Llm,
) -> Result<Value, String> {
    let root = input["root"].as_str().ok_or("input.root must be a string")?;
    let saved_in = input["saved"].as_object().ok_or("input.saved must be an object")?;
    let saved: BTreeMap<String, Option<String>> =
        saved_in.iter().map(|(path, copy)| (path.clone(), copy.as_str().map(String::from))).collect();
    for (name, data) in input["bytes"].as_object().into_iter().flatten() {
        let bytes: Vec<u8> = data.as_array().into_iter().flatten().map(|b| b.as_u64().unwrap_or(0) as u8).collect();
        let parent = Path::new(name).parent().unwrap_or(Path::new("."));
        fs::create_dir_all(parent).and_then(|_| fs::write(name, bytes)).map_err(|e| e.to_string())?;
    }
    let max_bytes = input["max_bytes"].as_u64().unwrap_or(1_000_000) as usize;
    let max_changes = input["max_changes"].as_u64().unwrap_or(1_000) as usize;
    session_diff::session_diff(root, &saved, max_bytes, max_changes)
}
