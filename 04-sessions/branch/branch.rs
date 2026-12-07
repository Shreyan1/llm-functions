// branch - copy a saved session up to a chosen message into a new session file.
//   let out = branch("session.jsonl", "try-b.jsonl", 6)?;   // keep messages 0 to 5, as load_session numbers them
//   let messages = &out["messages"];                         // carry on in the branch with append_message
//   println!("{}", out["repairs"]);                          // what loading the source had to repair
// Same JSON Lines format as session-resume. The source is only read; the target must not exist yet.
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};
use std::fs::OpenOptions;
use std::io::{ErrorKind, Write};
use std::path::Path;

const INTERRUPTED: &str = "Interrupted: the program stopped before this tool call finished, \
so whether it worked is unknown. Check before assuming it succeeded.";

pub fn branch(source: &str, target: &str, keep: usize) -> Result<Value, String> {
    // 1. Read the source and decode it (a cut multi-byte character harms only its own line).
    if !Path::new(source).exists() {
        return Err(format!("branch: no transcript file at {}", source));
    }
    let data = std::fs::read(source).map_err(|e| format!("branch: cannot read {}: {}", source, e))?;
    let text = String::from_utf8_lossy(&data);

    // 2. Replay the records as session-resume does. A compaction record replaces everything before it.
    let mut messages: Vec<Value> = Vec::new();
    let mut repairs: Vec<String> = Vec::new();
    for (n, line) in (1..).zip(text.split('\n')) {
        if line.trim_matches(|c| matches!(c, ' ' | '\t' | '\r')).is_empty() {
            continue;
        }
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

    // 3. Pair tool calls with their results, so message numbers match what load_session returns.
    let messages = pair_tool_calls(&messages, &mut repairs);

    // 4. Cut. A result only makes sense next to its call, so move back until the cut is not between them.
    if keep > messages.len() {
        return Err(format!("branch: keep is {} but the session has only {} messages", keep, messages.len()));
    }
    let mut cut = keep;
    while cut > 0 && cut < messages.len() && messages[cut]["role"] == "tool" {
        cut -= 1;
    }
    let kept = &messages[..cut];

    // 5. Write one compaction record that also names the source. create_new refuses an existing file,
    //    and one write call means a crash leaves at most one torn line.
    let record = json!({"type": "compaction", "messages": kept, "branch": {"source": source, "kept": cut}});
    let mut file = OpenOptions::new().write(true).create_new(true).open(target).map_err(|e| {
        if e.kind() == ErrorKind::AlreadyExists {
            format!("branch: a file already exists at {}", target)
        } else {
            format!("branch: cannot write {}: {}", target, e)
        }
    })?;
    file.write_all(format!("{}\n", record).as_bytes())
        .map_err(|e| format!("branch: cannot write {}: {}", target, e))?;
    Ok(json!({"messages": kept, "repairs": repairs}))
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
