// Test driver: builds fake models over the scripted server, runs the steps through model_switch, returns the result.

use serde_json::{json, Value};
use std::cell::{Cell, RefCell}; // rule: allow R9 because the fake models and the session are shared with Fn closures

// The model: (messages, tools) -> reply.
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;
type Boxed<'a> = Box<dyn Fn(&[Value], &[Value]) -> Result<Value, String> + 'a>;

#[path = "../model_switch.rs"]
mod model_switch;

// Raises each scripted error in turn (null: answer), then answers from the scripted server.
// "url" uses the real client at that address instead. "keep" puts the reasoning back into the
// message, as a client for an API that wants it back would: "field" or "think".
fn fake_model<'a>(spec: &'a Value, server: Llm<'a>) -> Boxed<'a> {
    if let Some(url) = spec["url"].as_str() {
        return Box::new(crate::llm::make_llm(url, spec["name"].as_str().unwrap_or(""), "", None));
    }
    let used = Cell::new(0); // rule: allow R9 because the fake model is an Fn closure that counts its calls
    Box::new(move |messages: &[Value], tools: &[Value]| {
        let n = used.get();
        used.set(n + 1);
        if let Some(step) = spec["script"].get(n).and_then(|s| s.as_str()) {
            return Err(step.to_string());
        }
        let mut reply = server(messages, tools)?;
        let reasoning = reply["reasoning"].as_str().unwrap_or("").to_string();
        if !reasoning.is_empty() && spec["keep"] == "field" {
            reply["message"]["reasoning_content"] = json!(reasoning);
        }
        if !reasoning.is_empty() && spec["keep"] == "think" {
            let content = reply["message"]["content"].as_str().unwrap_or("").to_string();
            reply["message"]["content"] = json!(format!("<think>{}</think>{}", reasoning, content));
        }
        Ok(reply)
    })
}

pub fn run(input: &Value, llm: Llm) -> Result<Value, String> {
    let specs = input["models"].as_array().ok_or("input.models must be a list")?;
    let boxed: Vec<Boxed> = specs.iter().map(|spec| fake_model(spec, llm)).collect();
    let name = |spec: &'_ Value| spec["name"].as_str().unwrap_or("").to_string();
    let names: Vec<String> = specs.iter().map(name).collect();
    let pairs = names.iter().zip(boxed.iter());
    let models: Vec<(&str, Llm)> = pairs.map(|(n, f)| (n.as_str(), f.as_ref() as Llm)).collect();
    // rule: allow R9 because model_switch shares the session with its wrapper
    let session = RefCell::new(input["session"].clone());
    let switched = model_switch::model_switch(&models, &session)?;
    let tools = input["tools"].as_array().cloned().unwrap_or_default();
    let mut convo = input["messages"].as_array().cloned().unwrap_or_default();
    let mut turns = Vec::new();
    for step in input["steps"].as_array().cloned().unwrap_or_default() {
        if let Some(command) = step["command"].as_str() {
            turns.push(json!({"command": model_switch::model_command(command, &models, &session)}));
            continue;
        }
        if let Some(name) = step["set_active"].as_str() {
            session.borrow_mut()["active"] = json!(name);
            continue;
        }
        if let Some(keep) = step["keep_last"].as_u64() { // what compaction does: system message + the last few
            let tail = convo.split_off(convo.len().saturating_sub(keep as usize).max(1));
            convo.truncate(1);
            convo.extend(tail);
            continue;
        }
        if let Some(text) = step["user"].as_str() {
            convo.push(json!({"role": "user", "content": text}));
        }
        if let Some(text) = step["tool"].as_str() {
            let calls = convo.last().and_then(|m| m["tool_calls"].as_array()).cloned().unwrap_or_default();
            for c in calls {
                convo.push(json!({"role": "tool", "tool_call_id": c["id"], "content": text}));
            }
        }
        let reply = switched(&convo, &tools)?;
        turns.push(json!({"model": reply["model"], "content": reply["message"]["content"]}));
        convo.push(reply["message"].clone());
    }
    let session = session.borrow().clone();
    Ok(json!({"turns": turns, "messages": convo, "session": session}))
}
