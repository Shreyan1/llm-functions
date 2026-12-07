// Test driver: reads a scenario input, calls one of the functions, returns the result.
// Input: {"op": "style", "choice"} | {"op": "list", "folder"} | {"op": "switch", "prompt", "current", "choice"}
//        | {"op": "chat", "core", "turns": [{"choice", "user"}]}, each with an optional "max_bytes".
// "write_bytes": {path: [bytes]} writes files that cannot be given as text, before the call.
// "chat" builds the system prompt from the first turn's style, switches style on later turns,
// and sends the conversation to the model each turn, so the requests show the system prompt sent.

use serde_json::{json, Value};

#[path = "../output_style.rs"]
mod output_style;

// The model: (messages, tools) -> reply.
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

fn text(v: &Value) -> &str {
    v.as_str().unwrap_or("")
}

fn chat(input: &Value, llm: Llm, max_bytes: usize) -> Result<Value, String> {
    let turns = input["turns"].as_array().ok_or("input.turns must be a list")?;
    let first = turns.first().ok_or("input.turns must not be empty")?;
    let style = output_style::output_style(text(&first["choice"]), max_bytes)?;
    let mut section = text(&style["section"]).to_string();
    let mut prompt = format!("{}\n\n{section}", text(&input["core"]));
    let mut messages = vec![json!({"role": "system", "content": prompt})];
    let (mut replies, mut changed) = (Vec::new(), Vec::new());
    for turn in turns {
        if messages.len() > 1 {
            let next = output_style::switch_style(&prompt, &section, text(&turn["choice"]), max_bytes)?;
            prompt = text(&next["prompt"]).to_string();
            section = text(&next["section"]).to_string();
            changed.push(next["changed"].clone());
            messages[0] = json!({"role": "system", "content": prompt});
        }
        messages.push(json!({"role": "user", "content": turn["user"]}));
        let reply = llm(&messages, &[])?;
        let content = text(&reply["message"]["content"]).to_string();
        messages.push(json!({"role": "assistant", "content": content}));
        replies.push(content);
    }
    Ok(json!({"replies": replies, "changed": changed}))
}

pub fn run(input: &Value, llm: Llm) -> Result<Value, String> {
    if let Some(files) = input["write_bytes"].as_object() {
        for (name, values) in files {
            let to_byte = |v: &Value| v.as_u64().unwrap_or(0) as u8;
            let bytes: Vec<u8> = values.as_array().map(|a| a.iter().map(to_byte).collect()).unwrap_or_default();
            std::fs::write(name, bytes).map_err(|e| e.to_string())?;
        }
    }
    let max_bytes = input["max_bytes"].as_u64().unwrap_or(4000) as usize;
    match text(&input["op"]) {
        "style" => output_style::output_style(text(&input["choice"]), max_bytes),
        "list" => output_style::list_styles(text(&input["folder"]), max_bytes),
        "switch" => output_style::switch_style(
            text(&input["prompt"]), text(&input["current"]), text(&input["choice"]), max_bytes),
        _ => chat(input, llm, max_bytes),
    }
}
