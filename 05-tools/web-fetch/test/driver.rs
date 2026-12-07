// Test driver: reads a scenario input, calls web_fetch, returns the result.
//
// Four kinds of input. "pages" is a scripted web, {url: {status, headers, body or bytes, error}},
// so no case ever touches the network. Every result lists the requests the getter received.
//   {tool: true, max_chars?}                 the tool definition
//   {url, start?, options...}                call web_fetch once
//   {urls, options...}                       call web_fetch for each URL in turn
//   {task}                                   give the model the tool and run its calls, at most 6 rounds
//   {addresses}                              sort IP addresses into public and refused
// options: max_bytes, max_chars, max_redirects, timeout, allow_private.

use serde_json::{json, Value};
// rule: allow R9 because the scripted getter only records the requests it is given, for the test to compare
use std::cell::RefCell;

#[path = "../web_fetch.rs"]
mod web_fetch;
use web_fetch::{HttpReply, Options};

// The model: (messages, tools) -> reply.
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

const SYSTEM: &str = "You are a helpful assistant. To read a web page, call the web_fetch tool.";
const BAD_ARGUMENTS: &str =
    "web_fetch: the arguments must be a JSON object with a url string and an optional start number.";

// rule: allow R9 because the scripted getter only records the requests it is given, for the test to compare
fn scripted_get(pages: &Value, requests: &RefCell<Vec<Value>>, url: &str, timeout: u64, max_bytes: usize)
    -> Result<HttpReply, String> {
    requests.borrow_mut().push(json!({"url": url, "timeout": timeout, "max_bytes": max_bytes}));
    let page = pages.get(url).ok_or("the test has no page at this address")?;
    if let Some(error) = page["error"].as_str() {
        return Err(error.to_string());
    }
    let mut body: Vec<u8> = match page["bytes"].as_array() {
        Some(bytes) => bytes.iter().map(|b| b.as_u64().unwrap_or(0) as u8).collect(),
        None => page["body"].as_str().unwrap_or("").as_bytes().to_vec(),
    };
    body.truncate(max_bytes);
    let headers = page["headers"].as_object().map(|h| {
        h.iter().map(|(k, v)| (k.clone(), v.as_str().unwrap_or("").to_string())).collect()
    });
    Ok(HttpReply { status: page["status"].as_u64().unwrap_or(200) as u16, headers: headers.unwrap_or_default(), body })
}

fn fetch(url: &str, start: usize, input: &Value, get: web_fetch::Get) -> Value {
    // One call: {"text"} or {"failed"} with the error text, which is written for the model.
    let defaults = Options::default();
    let options = Options {
        max_bytes: input["max_bytes"].as_u64().map_or(defaults.max_bytes, |n| n as usize),
        max_chars: input["max_chars"].as_u64().map_or(defaults.max_chars, |n| n as usize),
        max_redirects: input["max_redirects"].as_u64().map_or(defaults.max_redirects, |n| n as usize),
        timeout: input["timeout"].as_u64().unwrap_or(defaults.timeout),
        allow_private: input["allow_private"].as_bool().unwrap_or(false),
    };
    match web_fetch::web_fetch(url, start, get, &options) {
        Ok(text) => json!({"text": text}),
        Err(failed) => json!({"failed": failed}),
    }
}

fn run_model(task: &str, input: &Value, get: web_fetch::Get, llm: Llm) -> Result<Value, String> {
    let mut messages = vec![json!({"role": "system", "content": SYSTEM}), json!({"role": "user", "content": task})];
    let max_chars = input["max_chars"].as_u64().unwrap_or(10000) as usize;
    for round_number in 1..=6 {
        let reply = llm(&messages, &[web_fetch::web_fetch_tool(max_chars)])?;
        let message = reply["message"].clone();
        let calls = message["tool_calls"].as_array().cloned().unwrap_or_default();
        if calls.is_empty() {
            return Ok(json!({"rounds": round_number, "answer": message["content"]}));
        }
        let arguments = calls[0]["function"]["arguments"].as_str().unwrap_or("");
        let call: Value = serde_json::from_str(arguments).unwrap_or(Value::Null);
        let start = if call.get("start").is_some() { call["start"].as_u64() } else { Some(0) };
        let text = match (call["url"].as_str(), call.is_object(), start) {
            (Some(url), true, Some(start)) => {
                let outcome = fetch(url, start as usize, input, get);
                outcome.get("text").unwrap_or(&outcome["failed"]).as_str().unwrap_or("").to_string()
            }
            _ => BAD_ARGUMENTS.to_string(),
        };
        // Keep only the call we answered, so every tool call has its result.
        let mut answered = message.clone();
        answered["tool_calls"] = json!([calls[0].clone()]);
        messages.push(answered);
        messages.push(json!({"role": "tool", "tool_call_id": calls[0]["id"], "content": text}));
    }
    Ok(json!({"rounds": 6, "failed": "no answer after 6 rounds"}))
}

pub fn run(input: &Value, llm: Llm) -> Result<Value, String> {
    let requests = RefCell::new(Vec::new()); // rule: allow R9 because only scripted_get pushes to it
    let pages = input["pages"].clone();
    let get = |url: &str, timeout: u64, max_bytes: usize| scripted_get(&pages, &requests, url, timeout, max_bytes);
    if input.get("tool").is_some() {
        return Ok(web_fetch::web_fetch_tool(input["max_chars"].as_u64().unwrap_or(10000) as usize));
    }
    if let Some(addresses) = input["addresses"].as_array() {
        let (public, refused): (Vec<&Value>, Vec<&Value>) =
            addresses.iter().partition(|a| web_fetch::is_public_address(a.as_str().unwrap_or("")));
        return Ok(json!({"public": public, "refused": refused}));
    }
    let mut result = if let Some(task) = input["task"].as_str() {
        run_model(task, input, &get, llm)?
    } else if let Some(urls) = input["urls"].as_array() {
        let outcomes: Vec<Value> = urls.iter().map(|url| {
            let outcome = fetch(url.as_str().unwrap_or(""), 0, input, &get);
            outcome.get("text").unwrap_or(&outcome["failed"]).clone()
        }).collect();
        json!({"outcomes": outcomes})
    } else {
        let url = input["url"].as_str().ok_or("input.url must be a string")?;
        fetch(url, input["start"].as_u64().unwrap_or(0) as usize, input, &get)
    };
    result["requests"] = Value::Array(requests.borrow().clone());
    Ok(result)
}
