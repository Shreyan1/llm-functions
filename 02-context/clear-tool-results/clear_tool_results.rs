// clear_tool_results: free context by replacing old tool output with a short note. No model call.
//     let out = clear_tool_results(&messages, 3, 200, 2000, &[], 80);   // the defaults
//     // out["messages"], out["cleared"], out["chars_freed"]
// Takes OpenAI-style messages (serde_json values); returns a new value, same order, only old tool content changes.
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};
use std::collections::HashMap;

const START: &str = "[Old output of ";
const END: &str = "Call the tool again if you need it.]";

pub fn clear_tool_results(
    messages: &[Value],
    keep_recent: usize,
    min_chars: usize,
    min_batch_chars: usize,
    exclude_tools: &[String],
    max_args_chars: usize,
) -> Value {
    // 1. Protect the last keep_recent tool messages, and every result in a batch the model has not
    //    answered yet (tool messages at the very end): it is still using them.
    let batch = messages.iter().rev().take_while(|m| m["role"] == "tool").count();
    let tool_count = messages.iter().filter(|m| m["role"] == "tool").count();
    let protected_from = tool_count.saturating_sub(keep_recent.max(batch));
    let mut calls: HashMap<&str, (&str, &str)> = HashMap::new(); // tool_call id -> (name, arguments)
    let mut result: Vec<Value> = messages.to_vec();
    let (mut freed, mut cleared, mut seen) = (0, 0, 0);
    for (i, m) in messages.iter().enumerate() {
        // 2. Remember each call, then look at each tool result once.
        for call in m["tool_calls"].as_array().into_iter().flatten() {
            let f = &call["function"];
            calls.insert(
                call["id"].as_str().unwrap_or(""),
                (f["name"].as_str().unwrap_or(""), f["arguments"].as_str().unwrap_or("")),
            );
        }
        if m["role"] != "tool" {
            continue;
        }
        seen += 1;
        let content = m["content"].as_str().unwrap_or("");
        let length = content.chars().count();
        if seen > protected_from || length < min_chars {
            continue;
        }
        if content.starts_with(START) && content.ends_with(END) {
            continue; // already cleared
        }
        let (name, args) = calls.get(m["tool_call_id"].as_str().unwrap_or("")).copied().unwrap_or(("unknown", ""));
        if exclude_tools.iter().any(|t| t == name) {
            continue;
        }
        // 3. Build the note. Long arguments are left out so it never becomes a new big message.
        let shown = if !args.is_empty() && args.chars().count() <= max_args_chars {
            format!("{} (arguments {})", name, args)
        } else {
            name.to_string()
        };
        let note = format!("{}{} cleared to save space: {} characters. {}", START, shown, with_commas(length), END);
        let note_length = note.chars().count();
        if note_length >= length {
            continue; // clearing would not save anything
        }
        result[i]["content"] = json!(note);
        freed += length - note_length;
        cleared += 1;
    }
    // 4. Batch rule: an edited old message makes the server reprocess everything after it
    //    (prompt cache miss), so do nothing until the saving is worth that.
    if freed < min_batch_chars || cleared == 0 {
        return json!({ "messages": messages, "cleared": 0, "chars_freed": 0 });
    }
    json!({ "messages": result, "cleared": cleared, "chars_freed": freed })
}

// 4210 -> "4,210"
fn with_commas(n: usize) -> String {
    let digits = n.to_string();
    let mut out = String::new();
    for (i, ch) in digits.chars().enumerate() {
        if i > 0 && (digits.len() - i) % 3 == 0 {
            out.push(',');
        }
        out.push(ch);
    }
    out
}
