// session_resume - save a conversation to a file as it happens, and load it back.
//   append_message("session.jsonl", &json!({"role": "user", "content": "Hello"}))?;  // after every new message
//   append_compaction("session.jsonl", &compacted_messages)?;                         // after compacting
//   let loaded = load_session("session.jsonl")?;   // {"messages": [...], "repairs": ["...", ...]}
// The file is JSON Lines: one JSON object per line, only ever appended to. No model is called.
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};
use std::fs::OpenOptions;
use std::io::{Read, Seek, SeekFrom, Write};
use std::path::Path;

const INTERRUPTED: &str = "Interrupted: the program stopped before this tool call finished, \
so whether it worked is unknown. Check before assuming it succeeded.";

pub fn append_message(path: &str, message: &Value) -> Result<(), String> {
    if !message.is_object() {
        return Err("session_resume: a message must be an object".to_string());
    }
    append_record(path, &json!({"type": "message", "message": message}))
}

pub fn append_compaction(path: &str, messages: &[Value]) -> Result<(), String> {
    append_record(path, &json!({"type": "compaction", "messages": messages}))
}

fn append_record(path: &str, record: &Value) -> Result<(), String> {
    let fail = |what: &str, e: std::io::Error| format!("session_resume: cannot {} {}: {}", what, path, e);
    // 1. If a crash cut the last write, the file ends without a newline: start a new line.
    //    The cut-off fragment stays in the file; load_session skips it and says so.
    let mut line = format!("{}\n", record);
    let mut file = OpenOptions::new().read(true).append(true).create(true).open(path).map_err(|e| fail("open", e))?;
    let size = file.metadata().map_err(|e| fail("read", e))?.len();
    let mut last = *b"\n";
    if size > 0 {
        file.seek(SeekFrom::Start(size - 1)).map_err(|e| fail("read", e))?;
        file.read_exact(&mut last).map_err(|e| fail("read", e))?;
    }
    if last[0] != b'\n' {
        line.insert(0, '\n');
    }
    // 2. One write call, so a crash can only damage this last line.
    file.write_all(line.as_bytes()).map_err(|e| fail("write to", e))
}

pub fn load_session(path: &str) -> Result<Value, String> {
    // 1. Read and decode (a cut multi-byte character harms only its own line).
    if !Path::new(path).exists() {
        return Err(format!("session_resume: no transcript file at {}", path));
    }
    let data = std::fs::read(path).map_err(|e| format!("session_resume: cannot read {}: {}", path, e))?;
    let text = String::from_utf8_lossy(&data);
    let rows: Vec<(usize, &str)> = (1..)
        .zip(text.split('\n'))
        .filter(|(_, line)| !line.trim_matches(|c| matches!(c, ' ' | '\t' | '\r')).is_empty())
        .collect();

    // 2. Replay the records. A compaction record replaces everything before it.
    let mut messages: Vec<Value> = Vec::new();
    let mut repairs: Vec<String> = Vec::new();
    for (n, line) in rows {
        let Ok(record) = serde_json::from_str::<Value>(line) else {
            repairs.push(format!("Skipped line {} because it is not valid JSON.", n)); // a torn write, or an edit
            continue;
        };
        if record["type"] == "message" && record["message"].is_object() {
            messages.push(record["message"].clone());
        } else if record["type"] == "compaction" && record["messages"].is_array() {
            messages = record["messages"].as_array().cloned().unwrap_or_default();
        } else {
            repairs.push(format!("Skipped line {} because it is not a record this version understands.", n));
        }
    }

    // 3. Pair tool calls with their results.
    Ok(json!({"messages": pair_tool_calls(&messages, &mut repairs), "repairs": repairs}))
}

fn pair_tool_calls(messages: &[Value], repairs: &mut Vec<String>) -> Vec<Value> {
    // One pass; the final null flushes the last calls.
    let mut out: Vec<Value> = Vec::new();
    let mut pending: Vec<Value> = Vec::new();
    for m in messages.iter().chain(std::iter::once(&Value::Null)) {
        if m["role"] == "tool" {
            let id = m["tool_call_id"].as_str().unwrap_or("");
            if let Some(at) = pending.iter().position(|call| call["id"] == id) {
                pending.remove(at);
                out.push(m.clone());
            } else {
                repairs.push(format!("Dropped a tool result ({}) because no tool call asked for it.", id));
            }
            continue;
        }
        // A call still waiting means the program stopped mid-tool: say so, so the
        // model does not assume it worked.
        for call in pending.drain(..) {
            let id = call["id"].as_str().unwrap_or("");
            repairs.push(format!(
                "Added a result for the tool call {} ({}), which had none, saying it was interrupted.",
                id,
                call["function"]["name"].as_str().unwrap_or("unknown")
            ));
            out.push(json!({"role": "tool", "tool_call_id": id, "content": INTERRUPTED}));
        }
        if m.is_null() {
            break;
        }
        out.push(m.clone());
        if m["role"] == "assistant" {
            for call in m["tool_calls"].as_array().into_iter().flatten() {
                if !pending.iter().any(|p| p["id"] == call["id"]) {
                    pending.push(call.clone()); // a repeated id counts once
                }
            }
        }
    }
    out
}
