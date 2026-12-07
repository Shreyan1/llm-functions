// cache_friendly_prefix: say how much of the last request a server can reuse, and what broke it. No model call.
//     let report = prefix_report(&previous, &current)?;   // {"cause": "tools_reordered", "at": "tools[0]", ...}
//     let current = normalise_request(&current)?;         // tools sorted by name, JSON keys sorted
// A request is {"messages": [...], "tools": [...]} in OpenAI chat format. Both functions return new values.
// Key order is only seen with serde_json's "preserve_order" feature; without it, keys are always sorted.
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};
use std::collections::HashSet;

const CONTEXT: usize = 20; // code points shown before the first difference
const WIDTH: usize = 60; // code points shown in each excerpt
const NO_BREAK: &str = "No break. Everything the two requests have in common is unchanged.";
const KEY_ORDER: &str = "Same content as before, but the JSON keys are in a different order.";
const REORDERED: &str = "The same tools were sent in a different order.";
const DIGIT_HINT: &str = " The change starts in a number, often a date or a time.";

pub fn prefix_report(previous: &Value, current: &Value) -> Result<Value, String> {
    let (old_tools, old_messages) = parts(previous, "previous")?;
    let (new_tools, new_messages) = parts(current, "current")?;
    // 1. Serialise each tool and each message once: compact JSON, keys in the order given.
    let dump_all = |items: &[Value]| items.iter().map(|v| v.to_string()).collect::<Vec<String>>();
    let (a_tools, b_tools) = (dump_all(old_tools), dump_all(new_tools));
    let (a_msgs, b_msgs) = (dump_all(old_messages), dump_all(new_messages));
    let total: usize = b_tools.iter().chain(b_msgs.iter()).map(|s| s.len()).sum();
    // 2. Tools first: hosted APIs build the cached prefix as tools, then system, then messages.
    let t = same_start(&a_tools, &b_tools);
    if t < a_tools.len().max(b_tools.len()) {
        let (cause, detail) = tool_cause(old_tools, new_tools, t);
        let (a, b) = (a_tools.get(t).map_or("", |s| s), b_tools.get(t).map_or("", |s| s));
        return Ok(report(&b_tools[..t], a, b, cause, &format!("tools[{t}]"), detail, total));
    }
    // 3. Then messages. Adding messages at the end (or dropping them from the end) breaks nothing.
    let m = same_start(&a_msgs, &b_msgs);
    let mut shared = b_tools.clone();
    shared.extend_from_slice(&b_msgs[..m]);
    if m == a_msgs.len().min(b_msgs.len()) {
        return Ok(report(&shared, "", "", "none", "", NO_BREAK.to_string(), total));
    }
    // 4. Name the cause of the first changed message.
    let role = new_messages[m]["role"].as_str().unwrap_or("");
    let (cause, detail) = if dump_sorted(&old_messages[m]) == dump_sorted(&new_messages[m]) {
        ("key_order", KEY_ORDER.to_string())
    } else if role == "system" {
        ("system_changed", "The system message changed.".to_string())
    } else {
        ("message_changed", format!("Message {m} ({role}) changed since the previous request."))
    };
    Ok(report(&shared, &a_msgs[m], &b_msgs[m], cause, &format!("messages[{m}]"), detail, total))
}

pub fn normalise_request(request: &Value) -> Result<Value, String> {
    // 5. Tools sorted by name (stable), then every object's keys sorted. Message text is left as it is.
    let (tools, _) = parts(request, "request")?;
    let mut out = request.clone();
    if !tools.is_empty() {
        let mut sorted = tools.to_vec();
        sorted.sort_by(|a, b| tool_name(a).cmp(tool_name(b)));
        out["tools"] = Value::Array(sorted);
    }
    out.sort_all_objects();
    Ok(out)
}

fn parts<'a>(request: &'a Value, label: &str) -> Result<(&'a [Value], &'a [Value]), String> {
    if !request.is_object() {
        return Err(format!("cache_friendly_prefix: {label} must be an object"));
    }
    let list = |key: &str| match &request[key] {
        Value::Null => Some(&[][..]),
        Value::Array(items) => Some(&items[..]),
        _ => None,
    };
    match (list("tools"), list("messages")) {
        (Some(tools), Some(messages)) => Ok((tools, messages)),
        _ => Err(format!("cache_friendly_prefix: {label}.tools and {label}.messages must be lists")),
    }
}

fn dump_sorted(value: &Value) -> String {
    let mut copy = value.clone();
    copy.sort_all_objects();
    copy.to_string()
}

fn tool_name(tool: &Value) -> &str {
    tool["function"]["name"].as_str().unwrap_or("")
}

fn same_start<T: PartialEq>(a: &[T], b: &[T]) -> usize {
    a.iter().zip(b.iter()).take_while(|(x, y)| x == y).count()
}

fn tool_cause(old: &[Value], new: &[Value], t: usize) -> (&'static str, String) {
    let old_names: Vec<&str> = old.iter().map(tool_name).collect();
    let new_names: Vec<&str> = new.iter().map(tool_name).collect();
    if t < old.len() && t < new.len() {
        if dump_sorted(&old[t]) == dump_sorted(&new[t]) {
            return ("key_order", KEY_ORDER.to_string());
        }
        if old_names[t] == new_names[t] {
            return ("tool_changed", format!("The definition of tool \"{}\" changed.", new_names[t]));
        }
    }
    let (mut a, mut b) = (old_names.clone(), new_names.clone());
    a.sort_unstable();
    b.sort_unstable();
    if a == b {
        return ("tools_reordered", REORDERED.to_string());
    }
    let (known, kept): (HashSet<&str>, HashSet<&str>) = (old_names.iter().copied().collect(), b.into_iter().collect());
    let mut added = new_names.iter().find(|n| !known.contains(*n));
    if added.is_none() && new.len() > old.len() {
        added = new_names.get(t);
    }
    if let Some(name) = added {
        return ("tool_added", format!("Tool \"{name}\" was added."));
    }
    let removed = old_names.iter().find(|n| !kept.contains(*n)).or(old_names.get(t)).map_or("", |n| n);
    ("tool_removed", format!("Tool \"{removed}\" was removed."))
}

fn report(shared: &[String], a: &str, b: &str, cause: &str, at: &str, detail: String, total: usize) -> Value {
    // The shared prefix is every matching item plus the matching start of the first changed one.
    let (ac, bc): (Vec<char>, Vec<char>) = (a.chars().collect(), b.chars().collect()); // code points
    let d = same_start(&ac, &bc);
    let prefix_bytes: usize = bc[..d].iter().map(|c| c.len_utf8()).sum();
    let shared_bytes = shared.iter().map(|s| s.len()).sum::<usize>() + prefix_bytes;
    let mut detail = detail;
    if cause == "system_changed" && d < ac.len().min(bc.len()) && ac[d].is_ascii_digit() && bc[d].is_ascii_digit() {
        detail += DIGIT_HINT;
    }
    let start = d.saturating_sub(CONTEXT);
    let excerpt = |cs: &[char]| cs.iter().skip(start).take(WIDTH).collect::<String>();
    json!({
        "cause": cause, "at": at, "detail": detail,
        "shared_items": shared.len(),
        "shared_tokens": shared_bytes.div_ceil(4),
        "current_tokens": total.div_ceil(4),
        "previous_text": excerpt(&ac), "current_text": excerpt(&bc),
    })
}
