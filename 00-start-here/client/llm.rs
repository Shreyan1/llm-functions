// llm - the only code in this project that talks to a model (OpenAI-compatible chat endpoint).
//
//   let llm = llm::make_llm("http://localhost:8080/v1", "my-model", "", None);   // or from_env()
//   let reply = llm(&[json!({"role": "user", "content": "Say hi"})], &[])?;      // &[] = no tools
//   println!("{}", reply["message"]["content"]);
//
// reply = {message, usage or null, finish_reason, reasoning}; normalise() repairs the ways
// local servers differ. Crates: serde_json and ureq 2. Temperature 0, timeout 600 s.
// Independent reference code. Not the source of any product.

use serde_json::{json, Map, Value};
use std::cell::Cell; // rule: allow R9 because the client closure is Fn, so its call counter needs a Cell
use std::io::Read;
use std::time::Duration;
const MAX_BYTES: u64 = 10_000_000; // the largest reply body read, 10 MB

pub fn make_llm(base_url: &str, model: &str, api_key: &str, max_tokens: Option<u64>)
    -> impl Fn(&[Value], &[Value]) -> Result<Value, String> {
    let url = format!("{}/chat/completions", base_url.trim_end_matches('/'));
    let (model, api_key) = (model.to_string(), api_key.to_string());
    let agent = ureq::AgentBuilder::new().timeout(Duration::from_secs(600)).build();
    let counter = Cell::new(0u64); // invented tool-call ids, across calls; rule: allow R9 because the closure is Fn

    move |messages: &[Value], tools: &[Value]| {
        let mut body = json!({"model": model, "messages": messages, "temperature": 0, "stream": false});
        if let Some(n) = max_tokens {
            body["max_tokens"] = json!(n);
        }
        if !tools.is_empty() {
            body["tools"] = json!(tools);
        }
        let mut request = agent.post(&url).set("Content-Type", "application/json");
        if !api_key.is_empty() {
            request = request.set("Authorization", &format!("Bearer {}", api_key));
        }
        let response = match request.send_string(&body.to_string()) {
            Ok(response) => response,
            Err(ureq::Error::Status(code, response)) => {
                // ureq reports a non-2xx status as an error that still carries the response
                let bytes = read_capped(response, &url)?;
                let shown: String = String::from_utf8_lossy(&bytes).chars().take(500).collect();
                return Err(format!("HTTP {}: {}", code, shown));
            }
            Err(e) => return Err(format!("cannot reach {}: {}", url, e)),
        };
        let bytes = read_capped(response, &url)?;
        // parser details differ by language, so the message stops at "not JSON"
        let data: Value = serde_json::from_slice(&bytes).map_err(|_| format!("the response from {} is not JSON", url))?;
        normalise(&data, &counter)
    }
}

// The body as bytes, refused past MAX_BYTES so a misbehaving server cannot fill memory.
fn read_capped(response: ureq::Response, url: &str) -> Result<Vec<u8>, String> {
    let mut bytes = Vec::new();
    match response.into_reader().take(MAX_BYTES + 1).read_to_end(&mut bytes) {
        Err(e) => Err(format!("cannot read the response from {}: {}", url, e)),
        Ok(n) if n as u64 > MAX_BYTES => Err(format!("the response from {} is over 10 MB", url)),
        Ok(_) => Ok(bytes),
    }
}

// LLM_BASE_URL, LLM_MODEL, LLM_API_KEY, LLM_MAX_TOKENS (not a whole number: no limit).
pub fn from_env() -> impl Fn(&[Value], &[Value]) -> Result<Value, String> {
    let var = |name: &str, default: &str| std::env::var(name).unwrap_or_else(|_| default.to_string());
    let max_tokens = var("LLM_MAX_TOKENS", "");
    let max_tokens = max_tokens.trim();
    let max_tokens = max_tokens.bytes().all(|b| b.is_ascii_digit()).then(|| max_tokens.parse::<u64>().ok()).flatten();
    let base_url = var("LLM_BASE_URL", "http://localhost:8080/v1");
    make_llm(&base_url, &var("LLM_MODEL", "local"), &var("LLM_API_KEY", ""), max_tokens)
}

// Python-style truthiness: null, false, 0, "", [] and {} are all empty.
fn is_truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64() != Some(0.0),
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
    }
}

fn text(value: Option<&Value>) -> String {
    value.and_then(|v| v.as_str()).unwrap_or("").to_string()
}

// rule: allow R9 because the client closure is Fn, so the counter needs a Cell
pub fn normalise(data: &Value, counter: &Cell<u64>) -> Result<Value, String> {
    // 1. Take the first choice; content and reasoning must be strings.
    let choices = data.get("choices").and_then(|c| c.as_array());
    let choice = choices.and_then(|c| c.first()).ok_or("response has no choices")?;
    let empty = json!({});
    let raw = choice.get("message").filter(|m| is_truthy(m)).unwrap_or(&empty);
    let content = text(raw.get("content"));
    let reasoning = [raw.get("reasoning_content"), raw.get("reasoning")].into_iter().flatten().find(|v| is_truthy(v));
    let reasoning = text(reasoning);

    // 2. Thinking text leaked into the answer: move it to reasoning unless the server gave one.
    let (mut content, leaked) = strip_think(&content);
    let reasoning = if reasoning.is_empty() { leaked } else { reasoning };

    // 3. The server could not parse a tool call and left it in the text: recover it.
    let mut calls = raw.get("tool_calls").and_then(|c| c.as_array()).cloned().unwrap_or_default();
    if calls.is_empty() {
        (content, calls) = extract_text_tool_calls(&content);
    }

    // 4. Repair each call: arguments as a JSON string, an id the tool result can point at.
    let mut tool_calls = Vec::new();
    for call in &calls {
        let function = call.get("function").filter(|f| is_truthy(f)).unwrap_or(&empty);
        let arguments = match function.get("arguments") {
            None | Some(Value::Null) => "{}".to_string(),
            Some(Value::String(s)) => s.clone(),
            Some(other) => other.to_string(), // sent as an object
        };
        let id = call.get("id").filter(|id| is_truthy(id)).cloned().unwrap_or_else(|| {
            counter.set(counter.get() + 1);
            json!(format!("call_{}", counter.get()))
        });
        let name = text(function.get("name"));
        tool_calls.push(json!({"id": id, "type": "function", "function": {"name": name, "arguments": arguments}}));
    }

    // 5. Some servers say "stop" after a tool call. "length" is kept: the last call may be cut off.
    let mut message = json!({"role": "assistant", "content": content});
    let mut finish_reason = Some(text(choice.get("finish_reason"))).filter(|f| !f.is_empty()).unwrap_or("stop".into());
    if !tool_calls.is_empty() {
        message["tool_calls"] = Value::Array(tool_calls);
        if finish_reason != "length" {
            finish_reason = "tool_calls".to_string();
        }
    }

    // 6. Usage only when the server reports an integer prompt_tokens.
    let u = &data["usage"];
    let prompt = u.get("prompt_tokens").filter(|v| v.is_i64() || v.is_u64());
    let completion = u.get("completion_tokens").filter(|v| is_truthy(v)).cloned().unwrap_or(json!(0));
    let usage = prompt.map_or(Value::Null, |p| json!({"prompt_tokens": p, "completion_tokens": completion}));
    Ok(json!({"message": message, "usage": usage, "finish_reason": finish_reason, "reasoning": reasoning}))
}

// Remove every <think>...</think>; returns (clean content, thinking text). 7 and 8 are the tag lengths.
pub fn strip_think(content: &str) -> (String, String) {
    let mut content = content.to_string();
    let mut thinking: Vec<String> = Vec::new();
    // rule: allow R2 because each turn removes a tag, so the text shrinks
    while let Some(end) = content.find("</think>") {
        match content.find("<think>") {
            Some(start) if start < end => {
                thinking.push(content[start + 7..end].to_string());
                content = format!("{}{}", &content[..start], &content[end + 8..]);
            }
            _ => { // closing tag only: the opening tag was part of the prompt
                thinking.push(content[..end].to_string());
                content = content[end + 8..].to_string();
            }
        }
    }
    if thinking.is_empty() {
        return (content, String::new());
    }
    let parts: Vec<&str> = thinking.iter().map(|t| t.trim()).collect();
    (content.trim().to_string(), parts.join("\n"))
}

// Recover tool calls the server left as <tool_call>...</tool_call> text; stop at the first that does not parse.
// A last block with no closing tag runs to the end of the text. 11 and 12 are the tag lengths.
pub fn extract_text_tool_calls(content: &str) -> (String, Vec<Value>) {
    let mut content = content.to_string();
    let mut calls = Vec::new();
    // rule: allow R2 because each turn removes a tag, so the text shrinks
    while let Some(start) = content.find("<tool_call>") {
        let end = content[start..].find("</tool_call>").map(|offset| start + offset);
        let after = end.map_or(content.len(), |end| end + 12);
        let Some(call) = parse_tool_call(&content[start + 11..end.unwrap_or(after)]) else { break };
        calls.push(call);
        content = format!("{}{}", &content[..start], &content[after..]);
    }
    let content = if calls.is_empty() { content } else { content.trim().to_string() };
    (content, calls)
}

// One block as {"function": {"name", "arguments"}}, or None. Two forms:
// <function=NAME><parameter=KEY>value</parameter>...</function> (Qwen3), values as strings;
// {"name": ..., "arguments" or "parameters": ...} (JSON; Llama 3 says "parameters").
fn parse_tool_call(text: &str) -> Option<Value> {
    let text = text.trim();
    if let Some(body) = text.strip_prefix("<function=").and_then(|t| t.strip_suffix("</function>")) {
        let (name, mut rest) = body.split_once('>').unwrap_or((body, ""));
        let mut arguments = Map::new();
        // rule: allow R2 because each turn removes a tag, so the text shrinks
        while let Some(p) = rest.find("<parameter=") {
            let q = p + rest[p..].find('>')?;
            let r = q + rest[q..].find("</parameter>")?;
            let value = &rest[q + 1..r];
            let value = value.strip_prefix('\n').unwrap_or(value);
            arguments.insert(rest[p + 11..q].to_string(), json!(value.strip_suffix('\n').unwrap_or(value)));
            rest = &rest[r + 12..];
        }
        return (!name.is_empty()).then(|| json!({"function": {"name": name, "arguments": arguments}}));
    }
    let parsed: Value = serde_json::from_str(text).ok()?;
    let name = parsed.get("name")?.as_str()?;
    let arguments = parsed.get("arguments").or(parsed.get("parameters")).cloned().unwrap_or(Value::Null);
    Some(json!({"function": {"name": name, "arguments": arguments}}))
}
