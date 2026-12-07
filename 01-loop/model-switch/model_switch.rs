// model_switch - one llm over several models: switch between turns, fall back when one fails.
//
//   let session = RefCell::new(json!({"active": "big"}));
//   let llm = model_switch(&[("big", &big), ("small", &small)], &session)?;
//   let out = agent_loop(&messages, &llm, &tools, &run_tools, 20, None)?;   // reply["model"] names who answered
//   println!("{:?}", model_command("/model small", &models, &session));   // the next turn goes to small
//
// models: (name, llm) pairs, in fallback order. session: a JSON object the caller keeps and the wrapper updates.
// Independent reference code. Not the source of any product.

use serde_json::{json, Map, Value};
use std::cell::RefCell; // rule: allow R9 because the wrapper is an Fn closure, so the session it updates is a RefCell

// The model: (messages, tools) -> reply.
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;
// The wrapped model, used like any other model.
pub type Switched<'a> = Box<dyn Fn(&[Value], &[Value]) -> Result<Value, String> + 'a>;

const REASONING_KEYS: [&str; 4] = ["reasoning_content", "reasoning", "thinking", "reasoning_details"];
const NO_TOOLS: [&str; 2] = ["does not support tools", "tools param requires"]; // Ollama; llama.cpp without --jinja
const MAX_LOG: usize = 20; // fallback records kept in session["log"], newest last
const MAX_ERROR: usize = 200; // code points of an error kept in a record

// rule: allow R9 because the session is shared by the caller and the Fn wrapper, which updates it
pub fn model_switch<'a>(models: &'a [(&'a str, Llm<'a>)], session: &'a RefCell<Value>) -> Result<Switched<'a>, String> {
    let names: Vec<&str> = models.iter().map(|(name, _)| *name).collect();
    if names.is_empty() {
        return Err("model_switch: no models given".to_string());
    }
    if (1..names.len()).any(|i| names[..i].contains(&names[i])) {
        return Err("model_switch: model names must be unique".to_string());
    }
    check_active(&session.borrow(), &names)?;
    for (key, empty) in [("answered", json!("")), ("owners", json!([])), ("length", json!(0)), ("log", json!([])),
        ("calls", json!(0))] {
        if session.borrow().get(key).is_none() {
            session.borrow_mut()[key] = empty;
        }
    }

    Ok(Box::new(move |messages: &[Value], tools: &[Value]| -> Result<Value, String> {
        // 1. Order: the active model first, then the others in the order given.
        let active = check_active(&session.borrow(), &names)?;
        let order = models.iter().filter(|m| m.0 == active).chain(models.iter().filter(|m| m.0 != active));
        let calls = session.borrow()["calls"].as_u64().unwrap_or(0) + 1;
        session.borrow_mut()["calls"] = json!(calls);
        let mut failed: Vec<String> = Vec::new();

        // 2. The conversation got shorter (compacted, rewound): credit what is left to the last model.
        if (messages.len() as u64) < session.borrow()["length"].as_u64().unwrap_or(0) {
            let answered = session.borrow()["answered"].clone();
            let reset = if answered == "" { json!([]) } else { json!([[0, answered]]) };
            session.borrow_mut()["owners"] = reset;
        }
        let owners = session.borrow()["owners"].as_array().cloned().unwrap_or_default();

        for (name, model) in order {
            // 3. Leave out the reasoning other models wrote; the model's own is sent back unchanged.
            let request = for_model(messages, &owners, name);
            let reply = match model(&request, tools) {
                Ok(reply) => reply,
                Err(text) => {
                    // 4. Fall back only on failures another model could avoid; the rest propagate unchanged.
                    let Some(kind) = classify(&text) else { return Err(text) };
                    let error: String = text.chars().take(MAX_ERROR).collect();
                    failed.push(format!("{}: {}", name, error));
                    let mut log = session.borrow()["log"].as_array().cloned().unwrap_or_default();
                    log.push(json!({"call": calls, "model": name, "kind": kind, "error": error}));
                    let skip = log.len().saturating_sub(MAX_LOG);
                    session.borrow_mut()["log"] = json!(log[skip..]);
                    continue;
                }
            };

            // 5. Remember which model wrote the message that goes at this position, and report it.
            let mut s = session.borrow_mut();
            if owners.last().map_or(true, |o| o[1] != *name) {
                let mut grown = owners.clone();
                grown.push(json!([messages.len(), name]));
                s["owners"] = json!(grown);
            }
            s["answered"] = json!(name);
            s["length"] = json!(messages.len());
            let mut out = reply;
            out["model"] = json!(name);
            return Ok(out);
        }

        // 6. Every model failed in a way worth retrying elsewhere.
        Err(format!("model_switch: every model failed: {}", failed.join("; ")))
    }))
}

// "/model" lists the models; "/model NAME" makes NAME active from the next call. None: not a /model command.
// rule: allow R9 because the command changes the session the wrapper reads
pub fn model_command(text: &str, models: &[(&str, Llm)], session: &RefCell<Value>) -> Option<String> {
    let words: Vec<&str> = text.split_whitespace().collect();
    if words.first() != Some(&"/model") {
        return None;
    }
    let names: Vec<&str> = models.iter().map(|(name, _)| *name).collect();
    let available = format!("Available: {}.", names.join(", "));
    if words.len() == 1 {
        let active = session.borrow()["active"].as_str().unwrap_or("").to_string();
        return Some(format!("Active model: {}. {}", active, available));
    }
    let wanted = words[1..].join(" ");
    if !names.contains(&wanted.as_str()) {
        return Some(format!("Unknown model {}. {}", wanted, available));
    }
    session.borrow_mut()["active"] = json!(wanted);
    Some(format!("Now using {}. The conversation carries over.", wanted))
}

fn check_active(session: &Value, names: &[&str]) -> Result<String, String> {
    match session["active"].as_str() {
        Some(active) if names.contains(&active) => Ok(active.to_string()),
        _ => Err(format!("model_switch: the active model must be one of {}", names.join(", "))),
    }
}

// The kind of failure, read from the client's error text, or None when the request itself is at fault.
fn classify(error: &str) -> Option<&'static str> {
    if error.starts_with("cannot reach ") || error.starts_with("cannot read the response") {
        return Some("unreachable"); // connection refused, DNS failure, timeout, connection dropped
    }
    if !error.starts_with("HTTP ") {
        return None; // not an error from the server: a bad reply or a bug, which no other model fixes
    }
    let lower = error.to_lowercase();
    if NO_TOOLS.iter().any(|phrase| lower.contains(phrase)) {
        return Some("no_tools");
    }
    let status = error.get(5..8).unwrap_or("");
    if status == "404" {
        return Some("not_found"); // this server does not have the model
    }
    if status == "408" || status == "429" || status.starts_with('5') {
        return Some("overloaded");
    }
    None // 400 bad request, 401 bad key, 413 too long, ...: fix the request or the setup
}

// The messages as model `name` should see them. owners: [start index, model] pairs, in order.
fn for_model(messages: &[Value], owners: &[Value], name: &str) -> Vec<Value> {
    let mut out = Vec::with_capacity(messages.len());
    let (mut k, mut owner) = (0, "");
    for (i, m) in messages.iter().enumerate() {
        while k < owners.len() && owners[k][0].as_u64().unwrap_or(0) <= i as u64 {
            owner = owners[k][1].as_str().unwrap_or("");
            k += 1;
        }
        let foreign = m["role"] == "assistant" && !owner.is_empty() && owner != name;
        out.push(if foreign { without_reasoning(m) } else { m.clone() });
    }
    out
}

// A copy without reasoning fields or <think> text, which only the model that wrote them understands.
fn without_reasoning(message: &Value) -> Value {
    let mut clean = Map::new();
    for (key, value) in message.as_object().into_iter().flatten() {
        if !REASONING_KEYS.contains(&key.as_str()) {
            clean.insert(key.clone(), value.clone());
        }
    }
    clean.insert("content".to_string(), json!(strip_think(message["content"].as_str().unwrap_or(""))));
    Value::Object(clean)
}

// Remove every <think>...</think>, and text before a lone </think>. 7 and 8 are the tag lengths.
fn strip_think(content: &str) -> String {
    let mut content = content.to_string();
    let mut found = false;
    // rule: allow R2 because each turn removes a tag, so the text shrinks
    while let Some(end) = content.find("</think>") {
        content = match content.find("<think>") {
            Some(start) if start < end => format!("{}{}", &content[..start], &content[end + 8..]),
            _ => content[end + 8..].to_string(),
        };
        found = true;
    }
    if found {
        content.trim().to_string()
    } else {
        content
    }
}
