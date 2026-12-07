// tool_calling - run the tool calls in an assistant message and return one tool message per call.
//
//   let results = run_tool_calls(&reply["message"], &tools, &handlers, 8000)?;
//   messages.push(reply["message"].clone()); messages.extend(results);
//
// tools: the definitions sent to the model. handlers: tool name -> Fn(&args) -> Result<String, String>.
// Fails only for max_result_chars < 1: every other problem becomes that call's content, so the model can fix it.
// Independent reference code. Not the source of any product.

use serde_json::{from_str, json, Map, Value};
use std::collections::HashMap;

pub type Handler = Box<dyn Fn(&Value) -> Result<String, String>>;

const EMPTY_RESULT: &str = "(no output)";
const PREVIEW_CHARS: usize = 200;
const ARTICLES: [(&str, &str); 6] = [
    ("string", "a string"), ("number", "a number"), ("integer", "an integer"),
    ("boolean", "a boolean"), ("array", "an array"), ("object", "an object"),
];

pub fn run_tool_calls(message: &Value, tools: &[Value], handlers: &HashMap<String, Handler>,
                      max_result_chars: usize) -> Result<Vec<Value>, String> {
    if max_result_chars == 0 {
        return Err("tool_calling: max_result_chars must be a positive integer".to_string());
    }
    let mut schemas: HashMap<&str, &Value> = HashMap::new(); // tool name -> JSON Schema of its parameters
    let mut available = Vec::new(); // in definition order, for the unknown-tool message
    for tool in tools {
        let name = tool["function"]["name"].as_str().unwrap_or("");
        if schemas.insert(name, &tool["function"]["parameters"]).is_none() && handlers.contains_key(name) {
            available.push(name);
        }
    }
    let available = if available.is_empty() { "none".to_string() } else { available.join(", ") };

    let mut results = Vec::new();
    for call in message["tool_calls"].as_array().map(|c| c.as_slice()).unwrap_or(&[]) {
        let name = call["function"]["name"].as_str().unwrap_or("");
        let content = run_one(name, &call["function"]["arguments"], &schemas, handlers, &available);
        // 6. Never send empty content (some chat templates reject it), and keep it short.
        let mut content = if content.is_empty() { EMPTY_RESULT.to_string() } else { content };
        let chars: Vec<char> = content.chars().collect();
        if chars.len() > max_result_chars {
            // Keep the start and the end: errors and test summaries are usually last.
            let (head, tail) = (max_result_chars.div_ceil(2), max_result_chars / 2);
            let note = " characters not shown. Ask for a smaller part if you need them.]";
            let start: String = chars[..head].iter().collect();
            let end: String = chars[chars.len() - tail..].iter().collect();
            content = format!("{}\n[... {}{}\n{}", start, chars.len() - max_result_chars, note, end);
        }
        results.push(json!({"role": "tool", "tool_call_id": call["id"].as_str().unwrap_or(""), "content": content}));
    }
    Ok(results)
}

fn run_one(name: &str, raw: &Value, schemas: &HashMap<&str, &Value>, handlers: &HashMap<String, Handler>,
           available: &str) -> String {
    // 1. The tool must be defined and have a handler.
    let (Some(schema), Some(handler)) = (schemas.get(name), handlers.get(name)) else {
        let hint = "Call one of these by its exact name.";
        return format!("Error: there is no tool named \"{}\". Available tools: {}. {}", name, available, hint);
    };
    let properties = schema["properties"].as_object();
    let required = schema["required"].as_array().map(|r| r.as_slice()).unwrap_or(&[]);

    let error = |problem: String, fix: &str| -> String {
        // Every argument error lists the expected parameters, so the model can rebuild the whole call.
        let listed: Vec<String> = properties.into_iter().flatten().map(|(key, spec)| {
            let required = if required.iter().any(|r| r.as_str() == Some(key)) { ", required" } else { "" };
            format!("{} ({}{})", key, spec["type"].as_str().unwrap_or("any"), required)
        }).collect();
        let expected =
            if listed.is_empty() { String::new() } else { format!("\nExpected parameters: {}.", listed.join(", ")) };
        format!("Error: the arguments for {}{}{}\nCall {} again with {}.", name, problem, expected, name, fix)
    };
    let as_object = "the arguments as one JSON object";

    // 2. Parse the arguments. Repairs: empty -> {}, and JSON encoded twice -> decode again.
    let mut args = match raw {
        Value::Null => json!({}),
        Value::String(text) if text.trim().is_empty() => json!({}),
        // On failure, a second chance: see repair_strings.
        Value::String(text) => match from_str(text).or_else(|_| from_str(&repair_strings(text))) {
            Ok(parsed) => parsed,
            Err(_) => return error(format!(" are not valid JSON: {}", preview(text)), as_object),
        },
        other => other.clone(), // already parsed by the caller
    };
    if let Some(parsed) = args.as_str().and_then(|text| from_str::<Value>(text).ok()) {
        args = parsed; // a plain string that is not JSON stays, and is reported as "not an object" below
    }

    // 3. The arguments must be an object.
    let Value::Object(args) = args else {
        return error(format!(" must be a JSON object, not {}.", kind(&args)), as_object);
    };

    // 4. Check them against the schema, all problems at once, making the small repairs it allows.
    let (fixed, problems) = check_arguments(&args, properties, required);
    if !problems.is_empty() {
        return error(format!(" have problems:\n- {}", problems.join("\n- ")), "corrected arguments");
    }

    // 5. Run the handler. A failure is reported to the model, not returned as Err.
    let e = match handler(&Value::Object(fixed)) {
        Ok(text) => return text,
        Err(e) => if e.is_empty() { "(no message)".to_string() } else { e },
    };
    format!("Error: the tool {} failed: {}\nFix the problem or try a different approach.", name, e)
}

fn check_arguments(args: &Map<String, Value>, properties: Option<&Map<String, Value>>, required: &[Value])
                   -> (Map<String, Value>, Vec<String>) {
    // null for an optional parameter means "not given": small models often send "offset": null.
    let mut fixed = args.clone();
    fixed.retain(|key, value| !value.is_null() || required.iter().any(|r| r.as_str() == Some(key)));
    let mut problems: Vec<String> = required.iter().filter_map(|key| key.as_str())
        .filter(|key| !args.contains_key(*key))
        .map(|key| format!("missing required parameter \"{}\"", key)).collect();
    let Some(properties) = properties else {
        return (fixed, problems); // no properties listed: accept any keys
    };
    for (key, mut value) in fixed.clone() {
        let Some(spec) = properties.get(&key) else {
            // Rejected, not ignored: a misspelt optional parameter would otherwise vanish silently.
            problems.push(format!("unknown parameter \"{}\"", key));
            continue;
        };
        let wanted = spec["type"].as_str().unwrap_or("any");
        // Small models often quote numbers and booleans. Undo that when the schema is clear.
        if let Some(text) = value.as_str() {
            let digits = text.strip_prefix('-').unwrap_or(text);
            // Matches -?[0-9]{1,15}: short enough to be exact in every language.
            let whole_number = (1..=15).contains(&digits.len()) && digits.bytes().all(|b| b.is_ascii_digit());
            if (wanted == "integer" || wanted == "number") && whole_number {
                value = json!(text.parse::<i64>().unwrap_or(0));
            } else if wanted == "boolean" && (text == "true" || text == "false") {
                value = json!(text == "true");
            }
            fixed.insert(key.clone(), value.clone());
        }
        let got = kind(&value);
        let whole = value.as_f64().is_some_and(|f| f.fract() == 0.0);
        let article = ARTICLES.iter().find(|(t, _)| *t == wanted).map(|(_, a)| *a);
        if let Some(article) = article.filter(|a| *a != got && !(wanted == "integer" && whole)) {
            problems.push(format!("\"{}\" must be {}, not {}", key, article, got));
        } else if let Some(choices) = spec["enum"].as_array() {
            // Compare as JSON text, so true is not 1 and the three languages agree.
            let choices: Vec<String> = choices.iter().map(|v| v.to_string()).collect();
            let text = value.to_string();
            if !choices.contains(&text) {
                problems.push(format!("\"{}\" must be one of {}, not {}", key, choices.join(", "), preview(&text)));
            }
        }
    }
    (fixed, problems)
}

// How error messages name a JSON value.
fn kind(value: &Value) -> &'static str {
    match value {
        Value::Null => "null",
        Value::Bool(_) => "a boolean",
        Value::Number(_) => "a number",
        Value::String(_) => "a string",
        Value::Array(_) => "an array",
        Value::Object(_) => "an object",
    }
}

// Quote at most PREVIEW_CHARS characters of what the model sent.
fn preview(text: &str) -> String {
    let kept: String = text.chars().take(PREVIEW_CHARS).collect();
    if kept.len() < text.len() { kept + "..." } else { kept }
}

// Inside string literals only: escape raw newlines, returns and tabs, and double a backslash
// that starts an invalid escape (a regex's \d, a Windows path). A valid document never changes.
fn repair_strings(text: &str) -> String {
    let chars: Vec<char> = text.chars().collect();
    let (mut out, mut inside, mut i) = (String::new(), false, 0);
    while i < chars.len() {
        let (c, after) = (chars[i], chars.get(i + 1).copied().unwrap_or(' '));
        let hex4 = || chars.len() >= i + 6 && chars[i + 2..i + 6].iter().all(|h| h.is_ascii_hexdigit());
        match (inside, c) {
            (true, '\\') if "\"\\/bfnrt".contains(after) || (after == 'u' && hex4()) => {
                out.extend([c, after]);
                i += 1;
            }
            (true, '\\') => out.push_str("\\\\"),
            (true, '\n') => out.push_str("\\n"),
            (true, '\r') => out.push_str("\\r"),
            (true, '\t') => out.push_str("\\t"),
            (_, '"') => {
                inside = !inside;
                out.push(c);
            }
            _ => out.push(c),
        }
        i += 1;
    }
    out
}
