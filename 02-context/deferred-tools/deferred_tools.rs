// deferred_tools - send a one-line index of many tools, and full definitions only of those the model loads.
//
//   let state = deferred_tools(&tools, &[], None, &keep, 10, 5)?;                // first request
//   let state = deferred_tools(&tools, &loaded, Some(arguments), &keep, 10, 5)?; // the model called load_tools
//   // send state["tools"] with the next request; state["content"] is the tool result for that call
//
// tools: OpenAI tool definitions (serde_json values). Returns {"tools", "loaded", "content"}; inputs unchanged.
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};
use std::collections::{HashMap, HashSet};

const LOAD_TOOLS: &str = "load_tools";
const INTRO: &str = "Load the full definitions of more tools so that you can call them. Give exact names from \
this list, or a few words to search for. Tools you can load:";
const HOW: &str = r#"load_tools needs a JSON object such as {"names": ["read_file"]} or {"query": "edit a file"}."#;
const HINT: &str = "Use an exact name from the list in the load_tools description, or other search words.";
const PUNCTUATION: &str = ".,;:!?\"'`()[]{}";
const STOP_WORDS: [&str; 9] = ["the", "and", "for", "with", "from", "that", "this", "tool", "tools"];
const LINE_CHARS: usize = 80;

pub fn deferred_tools(
    tools: &[Value],
    loaded: &[String],
    arguments: Option<&str>,
    keep: &[String],
    max_loaded: usize,
    max_results: usize,
) -> Result<Value, String> {
    if max_loaded < 1 {
        return Err("deferred_tools: max_loaded must be 1 or more".to_string());
    }
    if max_results < 1 {
        return Err("deferred_tools: max_results must be 1 or more".to_string());
    }
    // 1. Index: every tool by name, and one line for each tool that is not kept.
    let keep_set: HashSet<&str> = keep.iter().map(String::as_str).collect();
    let mut by_name: Vec<(&str, &Value)> = Vec::new(); // in the order of tools
    let mut position: HashMap<&str, usize> = HashMap::new(); // name -> position in by_name
    let mut lower: HashMap<String, usize> = HashMap::new(); // lower-case name -> position in by_name
    let (mut kept, mut index) = (Vec::new(), Vec::new());
    for tool in tools {
        let name = tool["function"]["name"].as_str().filter(|n| !n.is_empty());
        let name = name.ok_or("deferred_tools: every tool needs a function name")?;
        if position.contains_key(name) || name == LOAD_TOOLS {
            return Err(format!("deferred_tools: two tools are named \"{name}\""));
        }
        position.insert(name, by_name.len());
        lower.insert(name.to_lowercase(), by_name.len());
        by_name.push((name, tool));
        if keep_set.contains(name) {
            kept.push(tool.clone());
        } else {
            let first = tool["function"]["description"].as_str().unwrap_or("").trim().split('\n').next().unwrap_or("");
            index.push(format!("- {name}: {}", clip(first, LINE_CHARS)));
        }
    }
    if let Some(name) = keep.iter().find(|n| !position.contains_key(n.as_str())) {
        return Err(format!("deferred_tools: \"{name}\" in keep is not in tools"));
    }
    let mut names: Vec<String> = Vec::new(); // drop repeats, keep the order of loading
    for name in loaded {
        if !position.contains_key(name.as_str()) || keep_set.contains(name.as_str()) {
            return Err(format!("deferred_tools: \"{name}\" in loaded is not a deferred tool"));
        }
        if !names.contains(name) {
            names.push(name.clone());
        }
    }

    // 2. Handle the model's load_tools call, if there is one.
    let mut content = String::new();
    if let Some(text) = arguments {
        (names, content) = load(text, &by_name, &lower, &keep_set, names, max_loaded, max_results);
    }

    // 3. Next tools list: kept tools, load_tools, then loaded tools in the order they were loaded.
    //    Loaded tools only ever join at the end, so the start of the request stays the same.
    let mut result = kept;
    if !index.is_empty() {
        result.push(load_tools_definition(&index));
    }
    result.extend(names.iter().filter_map(|n| position.get(n.as_str())).map(|&i| by_name[i].1.clone()));
    Ok(json!({"tools": result, "loaded": names, "content": content}))
}

fn load(
    text: &str,
    by_name: &[(&str, &Value)],
    lower: &HashMap<String, usize>,
    keep_set: &HashSet<&str>,
    loaded: Vec<String>,
    max_loaded: usize,
    max_results: usize,
) -> (Vec<String>, String) {
    // 2a. Read the arguments; a small model may send "" for {} or text that is not JSON.
    let parsed = if text.trim().is_empty() { Ok(json!({})) } else { serde_json::from_str(text) };
    let args: Value = parsed.unwrap_or(Value::Null);
    let Some(obj) = args.as_object() else {
        return (loaded, HOW.to_string());
    };
    let given = obj.get("names").or_else(|| obj.get("name")).unwrap_or(&Value::Null); // a common small-model slip
    let raw = given.as_array().cloned().unwrap_or_else(|| vec![given.clone()]);
    let query = clip(obj.get("query").and_then(Value::as_str).unwrap_or("").trim(), 200);
    let asked: Vec<String> = raw.iter().filter_map(Value::as_str).flat_map(split).collect(); // "a, b" -> a and b
    if asked.is_empty() && query.is_empty() {
        return (loaded, HOW.to_string());
    }

    // 2b. Exact names, ignoring case. Names not found are searched for as words.
    let (mut wanted, mut missing) = (Vec::new(), Vec::new());
    for w in &asked {
        match lower.get(&w.to_lowercase()) {
            Some(&i) => wanted.push(by_name[i].0.to_string()),
            None => missing.push(w.clone()),
        }
    }
    let hits = search(&format!("{query} {}", missing.join(" ")), by_name, max_results);

    // 2c. Load what is new, up to max_loaded; already loaded and kept tools stay as they are.
    let have: HashSet<&String> = loaded.iter().collect();
    let mut seen: HashSet<String> = HashSet::new();
    let (mut new, mut already, mut over): (Vec<String>, Vec<String>, Vec<String>) = (vec![], vec![], vec![]);
    for name in wanted.into_iter().chain(hits.iter().cloned()) {
        if !seen.insert(name.clone()) {
            continue; // asked for twice
        }
        if have.contains(&name) || keep_set.contains(name.as_str()) {
            already.push(name);
        } else if loaded.len() + new.len() >= max_loaded {
            over.push(name);
        } else {
            new.push(name);
        }
    }
    let limit = format!("Not loaded, because at most {max_loaded} tools can be loaded:");
    let show = [
        (!new.is_empty(), format!("Loaded: {}. You can call them now.", new.join(", "))),
        (!already.is_empty(), format!("Already loaded: {}.", already.join(", "))),
        (!over.is_empty(), format!("{limit} {}.", over.join(", "))),
        (!missing.is_empty(), clip(&format!("Not found by name: {}", missing.join(", ")), 200) + "."),
        (!query.is_empty() && hits.is_empty(), format!("No tools match \"{query}\".")),
        (new.is_empty() && already.is_empty() && over.is_empty(), HINT.to_string()),
    ];
    let lines: Vec<String> = show.into_iter().filter(|(on, _)| *on).map(|(_, text)| text).collect();
    let mut result = loaded;
    result.extend(new);
    (result, lines.join("\n"))
}

fn search(text: &str, by_name: &[(&str, &Value)], max_results: usize) -> Vec<String> {
    // Score every tool, kept ones too. 2 for a word in its name, 1 for a word in its description or arguments.
    let words: Vec<String> = split(&text.to_lowercase())
        .into_iter()
        .filter(|w| w.chars().count() >= 3 && !STOP_WORDS.contains(&w.as_str()))
        .collect();
    let mut scored: Vec<(usize, usize, &str)> = Vec::new();
    for (position, (name, tool)) in by_name.iter().enumerate() {
        let f = &tool["function"];
        let params = f["parameters"]["properties"].as_object().map(|p| p.keys().cloned().collect::<Vec<_>>());
        let about = format!("{} {}", f["description"].as_str().unwrap_or(""), params.unwrap_or_default().join(" "));
        let (about, low) = (about.to_lowercase(), name.to_lowercase());
        let mut score = 0;
        for w in &words {
            score += if low.contains(w.as_str()) { 2 } else { usize::from(about.contains(w.as_str())) };
        }
        if score > 0 {
            scored.push((score, position, name)); // best score first, then the order of tools
        }
    }
    scored.sort_by(|a, b| b.0.cmp(&a.0).then(a.1.cmp(&b.1)));
    scored.into_iter().take(max_results).map(|s| s.2.to_string()).collect()
}

fn load_tools_definition(index: &[String]) -> Value {
    // A fresh definition each call, so a caller can change its own copy safely.
    json!({"type": "function", "function": {
        "name": LOAD_TOOLS,
        "description": format!("{INTRO}\n{}", index.join("\n")),
        "parameters": {"type": "object", "properties": {
            "names": {"type": "array", "items": {"type": "string"}, "description": "Exact tool names from the list."},
            "query": {"type": "string", "description": "Words to search for in tool names and descriptions."}
        }}
    }})
}

fn split(text: &str) -> Vec<String> {
    // Words split at commas and spaces, with punctuation trimmed from each end ("read_file()" -> "read_file").
    text.replace(',', " ")
        .split_whitespace()
        .map(|w| w.trim_matches(|c| PUNCTUATION.contains(c)).to_string())
        .filter(|w| !w.is_empty())
        .collect()
}

fn clip(text: &str, limit: usize) -> String {
    if text.chars().count() <= limit {
        return text.to_string();
    }
    text.chars().take(limit).collect::<String>() + "..."
}
