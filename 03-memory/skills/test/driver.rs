// Test driver: reads a scenario input, calls skills, then load_skill for each call, returns the result.
// Input: {folders, max_index_chars?, max_skill_bytes?, calls?, remove?, messages?, write_bytes?}.
// A call that is not a string is written out as compact JSON. "remove" deletes files after the index is built.
// With "messages", the index joins the first (system) message and the model's load_skill calls are run.

use serde_json::{json, Value};

#[path = "../skills.rs"]
mod skills;

// The model: (messages, tools) -> reply.
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

pub fn run(input: &Value, llm: Llm) -> Result<Value, String> {
    if let Some(files) = input["write_bytes"].as_object() {
        for (name, values) in files {
            let to_byte = |v: &Value| v.as_u64().unwrap_or(0) as u8;
            let bytes: Vec<u8> = values.as_array().map(|a| a.iter().map(to_byte).collect()).unwrap_or_default();
            std::fs::write(name, bytes).map_err(|e| e.to_string())?;
        }
    }
    let strings = |v: &Value| -> Vec<String> {
        v.as_array().into_iter().flatten().filter_map(Value::as_str).map(String::from).collect()
    };
    let folders = strings(&input["folders"]);
    let folders: Vec<&str> = folders.iter().map(String::as_str).collect();
    let max_index_chars = input["max_index_chars"].as_u64().unwrap_or(4000) as usize;
    let max_skill_bytes = input["max_skill_bytes"].as_u64().unwrap_or(20000) as usize;
    let found = skills::skills(&folders, max_index_chars, max_skill_bytes)?;
    for path in strings(&input["remove"]) {
        std::fs::remove_file(path).map_err(|e| e.to_string())?;
    }
    let mut calls = Vec::new();
    for call in input["calls"].as_array().into_iter().flatten() {
        calls.push(match call {
            Value::String(text) => text.clone(),
            other => serde_json::to_string(other).map_err(|e| e.to_string())?,
        });
    }
    if let Some(start) = input["messages"].as_array() {
        let mut messages = start.clone();
        let text = found["text"].as_str().unwrap_or("");
        messages[0]["content"] = json!(format!("{}\n\n{text}", start[0]["content"].as_str().unwrap_or("")));
        let tools: Vec<Value> = if found["tool"].is_null() { vec![] } else { vec![found["tool"].clone()] };
        let reply = llm(&messages, &tools)?;
        calls = reply["message"]["tool_calls"].as_array().into_iter().flatten()
            .filter(|c| c["function"]["name"] == "load_skill")
            .map(|c| c["function"]["arguments"].as_str().unwrap_or("").to_string())
            .collect();
    }
    let list = found["skills"].as_array().cloned().unwrap_or_default();
    let mut loads = Vec::new();
    for call in &calls {
        loads.push(skills::load_skill(&list, call, max_skill_bytes)?);
    }
    Ok(json!({"found": found, "loads": loads}))
}
