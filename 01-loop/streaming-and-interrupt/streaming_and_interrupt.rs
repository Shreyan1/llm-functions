// streaming_and_interrupt - read a streamed chat reply piece by piece, show it live, stop it on request.
//
//   let response = ureq::post(&url).send_string(&body)?;          // a body with "stream": true
//   let reply = read_stream(response.into_reader(), &mut show, &|| stop.load(Relaxed), 10_000_000, 100_000)?;
//   println!("{}", reply["finish_reason"]);                       // "interrupted" if should_stop fired
//
// reader: any std::io::Read, dropped (closed) before returning. on_text(kind, text) with kind "content" or
// "reasoning". Returns {message, usage, finish_reason, reasoning}, the client's reply shape.
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};
use std::collections::HashMap;
use std::io::Read;

const NO_EVENTS: &str = "read_stream: no server-sent events arrived, so the server may not support streaming";
const ENDED_EARLY: &str = "read_stream: the stream ended before the reply was finished";

#[derive(Default)]
struct Call { id: String, name: String, arguments: String }

#[derive(Default)]
struct State {
    content: String,
    reasoning: String,
    calls: Vec<Call>,
    index: HashMap<i64, usize>,
    finish: Option<String>,
    usage: Value,
    events: usize,
}

pub fn read_stream(
    mut reader: impl Read,
    on_text: &mut dyn FnMut(&str, &str),
    should_stop: &dyn Fn() -> bool,
    max_bytes: usize,
    max_chunks: usize,
) -> Result<Value, String> {
    if max_bytes < 1 {
        return Err("read_stream: max_bytes must be 1 or more".to_string());
    }
    if max_chunks < 1 {
        return Err("read_stream: max_chunks must be 1 or more".to_string());
    }
    let mut state = State::default();
    let interrupted = collect(&mut reader, &mut state, on_text, should_stop, max_bytes, max_chunks);
    drop(reader); // 6. Close on every way out, so the server stops generating for a reader who left
    Ok(build_reply(&state, interrupted?))
}

// Reads until [DONE], the end of the stream or a stop request. Returns true when stopped.
fn collect(reader: &mut dyn Read, state: &mut State, on_text: &mut dyn FnMut(&str, &str),
           should_stop: &dyn Fn() -> bool, max_bytes: usize, max_chunks: usize) -> Result<bool, String> {
    let mut buffer = [0u8; 16384];
    let mut pending: Vec<u8> = Vec::new();
    let mut total = 0;
    for _ in 0..max_chunks {
        // 1. Read one chunk, then check for a stop request before using it.
        let n = reader.read(&mut buffer).map_err(|e| e.to_string())?;
        if should_stop() {
            return Ok(true);
        }
        total += n;
        if total > max_bytes {
            return Err(format!("read_stream: the stream passed the limit of {max_bytes} bytes"));
        }

        // 2. Cut out complete lines; a piece without its newline waits for the next chunk.
        let chunk: &[u8] = if n == 0 { b"\n" } else { &buffer[..n] }; // the end of the stream also ends a last line
        pending.extend_from_slice(chunk);
        if !chunk.contains(&b'\n') {
            continue;
        }
        let text = std::mem::take(&mut pending);
        let mut lines: Vec<&[u8]> = text.split(|&b| b == b'\n').collect();
        pending = lines.pop().unwrap_or_default().to_vec();
        for line in lines {
            let line = String::from_utf8_lossy(line);
            if handle_line(line.strip_suffix('\r').unwrap_or(&line), state, on_text)? {
                return Ok(false);
            }
        }

        // 5. The stream ended without [DONE]: complete only if a finish_reason arrived.
        if n == 0 {
            if state.finish.is_none() {
                return Err((if state.events > 0 { ENDED_EARLY } else { NO_EVENTS }).to_string());
            }
            return Ok(false);
        }
    }
    Err(format!("read_stream: the stream passed the limit of {max_chunks} chunks"))
}

// One line of the event stream. Returns true at [DONE].
fn handle_line(line: &str, state: &mut State, on_text: &mut dyn FnMut(&str, &str)) -> Result<bool, String> {
    // 3. Only data lines matter: blank lines, ": ping" comments and other fields carry no reply.
    let Some(payload) = line.strip_prefix("data:").map(str::trim) else { return Ok(false) };
    if payload == "[DONE]" {
        return Ok(true);
    }
    let Ok(event) = serde_json::from_str::<Value>(payload) else {
        return Ok(false); // not JSON, such as a stray keep-alive word: skip it
    };
    if !event.is_object() {
        return Ok(false);
    }
    state.events += 1;

    // An error object sent mid-stream ends the read with the server's own message.
    if let Some(error) = event.get("error").filter(|e| !e.is_null()) {
        let message = if error.is_object() { error.get("message") } else { Some(error) };
        let message = message.and_then(|m| m.as_str()).map_or_else(|| error.to_string(), str::to_string);
        let clipped: String = message.chars().take(500).collect();
        return Err(format!("read_stream: the server sent an error: {clipped}"));
    }

    // 4. Merge the event: usage, finish_reason, text pieces (shown live), tool-call pieces.
    let usage = &event["usage"];
    if let Some(prompt) = usage.get("prompt_tokens").filter(|v| v.is_i64() || v.is_u64()) {
        let completion = usage.get("completion_tokens").filter(|v| v.is_i64() || v.is_u64()).cloned();
        state.usage = json!({"prompt_tokens": prompt, "completion_tokens": completion.unwrap_or(json!(0))});
    }
    let first = event["choices"].as_array().and_then(|c| c.first());
    let Some(choice) = first.filter(|c| c.is_object()) else { return Ok(false) }; // a usage-only chunk
    if let Some(finish) = choice["finish_reason"].as_str().filter(|f| !f.is_empty()) {
        state.finish = Some(finish.to_string());
    }
    let delta = &choice["delta"];
    // llama.cpp and DeepSeek say "reasoning_content"; newer vLLM says "reasoning"
    let thinking = delta["reasoning_content"].as_str().filter(|t| !t.is_empty()).or(delta["reasoning"].as_str());
    for (kind, text) in [("reasoning", thinking), ("content", delta["content"].as_str())] {
        let Some(text) = text.filter(|t| !t.is_empty()) else { continue };
        if kind == "reasoning" {
            state.reasoning.push_str(text);
        } else {
            state.content.push_str(text);
        }
        on_text(kind, text);
    }
    for call in delta["tool_calls"].as_array().into_iter().flatten() {
        if call.is_object() {
            merge_call(call, state);
        }
    }
    Ok(false)
}

// A tool call arrives in pieces: id and name once, arguments a few characters at a time.
fn merge_call(call: &Value, state: &mut State) {
    let function = &call["function"];
    let call_id = call["id"].as_str().unwrap_or("");
    let count = state.calls.len();
    let position = match call["index"].as_i64() {
        Some(index) => *state.index.entry(index).or_insert(count),
        // some servers leave out index: a piece with an id starts a call, one without continues the last
        None if !call_id.is_empty() || count == 0 => count,
        None => count - 1,
    };
    if position == count {
        state.calls.push(Call::default());
    }
    let entry = &mut state.calls[position];
    if entry.id.is_empty() {
        entry.id = call_id.to_string(); // some servers repeat id and name, so keep the first
    }
    if entry.name.is_empty() {
        entry.name = function["name"].as_str().unwrap_or("").to_string();
    }
    match &function["arguments"] {
        Value::String(piece) => entry.arguments.push_str(piece),
        Value::Null => {}
        whole => entry.arguments.push_str(&whole.to_string()), // sent whole, as an object
    }
}

// 7. The reply in the client's shape. A stopped reply keeps its text and drops every tool call.
fn build_reply(state: &State, interrupted: bool) -> Value {
    let mut message = json!({"role": "assistant", "content": state.content});
    if interrupted {
        // the last call may be cut off, and the user asked for nothing more to run
        return json!({"message": message, "usage": state.usage, "finish_reason": "interrupted",
                      "reasoning": state.reasoning});
    }
    let mut finish = state.finish.clone().unwrap_or_else(|| "stop".to_string());
    let mut tool_calls = Vec::new();
    for (n, c) in state.calls.iter().enumerate() {
        let id = if c.id.is_empty() { format!("call_{}", n + 1) } else { c.id.clone() };
        let arguments = if c.arguments.is_empty() { "{}" } else { &c.arguments };
        tool_calls.push(json!({"id": id, "type": "function",
                               "function": {"name": c.name, "arguments": arguments}}));
    }
    if !tool_calls.is_empty() {
        message["tool_calls"] = Value::Array(tool_calls);
        if finish != "length" {
            finish = "tool_calls".to_string(); // some servers say "stop" after a call
        }
    }
    json!({"message": message, "usage": state.usage, "finish_reason": finish, "reasoning": state.reasoning})
}
