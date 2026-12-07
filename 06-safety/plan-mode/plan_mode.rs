// plan_mode - keep an agent to read-only research until the user approves its plan.
//
//   let r = plan_mode(&json!({"mode": "planning"}), &tools, &read_only, None, None, "", 8000)?;  // first request
//   let r = plan_mode(&r["state"], &tools, &read_only, Some(&call), None, "", 8000)?;    // each call the model makes
//   let r = plan_mode(&r["state"], &tools, &read_only, None, Some(true), "", 8000)?;     // after action "ask"
//
// Returns {"state", "tools", "action": none|run|reply|ask, "message": tool message or null}; inputs unchanged.
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};
use std::collections::HashSet;

const PRESENT_PLAN: &str = "present_plan";
const ALIASES: [&str; 4] = ["present_plan", "exit_plan_mode", "exitplanmode", "submit_plan"]; // names learnt elsewhere
const BLANK: [char; 4] = [' ', '\t', '\r', '\n']; // trimmed from plans and feedback; the same in every language
const MODES: [&str; 3] = ["planning", "review", "normal"];
const PLAN_KEYS: [&str; 4] = ["plan", "steps", "content", "text"]; // "plan" first; the rest are small-model slips
const DESCRIPTION: &str = "Present your plan to the user for approval. Plan mode is on, so until the user approves \
a plan you can only use read-only tools. Research first. When you know what to do, call this with the whole plan \
as numbered steps that name the files to change and the commands to run. The user will approve it or tell you \
what to change.";
const BAD_PLAN: &str = "present_plan needs the whole plan as text in \"plan\", such as \
{\"plan\": \"1. Read config.py\\n2. Add the retry setting\\n3. Run the tests\"}.";
const WAITING: &str = "A plan is already waiting for the user's answer, so this one was not presented.";
const PLAN_OFF: &str =
    "Plan mode is off, so there is nothing to present. Carry on with the task using the tools you have.";
const APPROVED: &str = "The user approved your plan. Plan mode is off and all your tools are available again. \
Carry out the plan now, step by step.\n\nApproved plan:\n";
const REJECTED: &str = "The user did not approve the plan. Plan mode is still on, so keep to read-only tools.";
const NO_REASON: &str = " The user gave no reason. Ask the user what to change, or present a better plan.";

pub fn plan_mode(
    state: &Value,
    tools: &[Value],
    read_only: &[String],
    call: Option<&Value>,
    approve: Option<bool>,
    feedback: &str,
    max_plan_chars: usize,
) -> Result<Value, String> {
    // 1. Check the caller's input: a bad state or tool list would silently give the wrong tools.
    if max_plan_chars < 1 {
        return Err("plan_mode: max_plan_chars must be 1 or more".to_string());
    }
    if call.is_some() && approve.is_some() {
        return Err("plan_mode: pass a tool call or an answer, not both".to_string());
    }
    let (mut mode, mut plan, mut call_id) = read_state(state)?;
    let usable = check_tools(tools, read_only)?;
    let allowed: HashSet<&str> = read_only.iter().map(String::as_str).collect();

    // 2. The user's answer to a plan in review becomes the result of its present_plan call.
    let (mut action, mut content): (&str, Option<String>) = ("none", None);
    let mut reply_id = call.and_then(|c| c["id"].as_str()).unwrap_or("").to_string();
    if let Some(approved) = approve {
        if mode != "review" {
            return Err("plan_mode: there is no plan waiting for an answer".to_string());
        }
        (mode, reply_id) = (if approved { "normal" } else { "planning" }, call_id.clone());
        content = Some(answer_text(approved, &plan, feedback.trim_matches(BLANK)));
    }
    // 3. A tool call: present a plan, run a read-only tool, or refuse.
    else if let Some(call) = call {
        let name = call["function"]["name"].as_str().unwrap_or("");
        if is_alias(name) {
            if mode == "normal" {
                content = Some(PLAN_OFF.to_string()); // small models call it again after approval, from habit
            } else if mode == "review" {
                content = Some(WAITING.to_string()); // two plans in one message: the first one stands
            } else {
                match read_plan(&call["function"]["arguments"], max_plan_chars) {
                    Ok(text) => (mode, plan, call_id, action) = ("review", text, reply_id.clone(), "ask"),
                    Err(problem) => content = Some(problem),
                }
            }
        } else if mode == "normal" || allowed.contains(name) {
            action = "run";
        } else {
            content = Some(refused_text(name, &usable));
        }
    }

    // 4. Build the tool result, and the tools for the next request.
    let mut message = Value::Null;
    if let Some(text) = content {
        action = "reply";
        message = json!({"role": "tool", "tool_call_id": reply_id, "content": text});
    }
    let next: Vec<Value> = match mode {
        "normal" => tools.to_vec(),
        _ => usable.into_iter().cloned().chain([present_plan_definition()]).collect(),
    };
    let kept_id = if mode == "review" { call_id } else { String::new() };
    let new_state = json!({"mode": mode, "plan": plan, "call_id": kept_id});
    Ok(json!({"state": new_state, "tools": next, "action": action, "message": message}))
}

fn read_state(state: &Value) -> Result<(&str, String, String), String> {
    // The mode, the latest plan, and the id of the present_plan call waiting for an answer.
    let mode = state["mode"].as_str().unwrap_or("");
    let plan = state["plan"].as_str().unwrap_or("").to_string();
    let call_id = state["call_id"].as_str().unwrap_or("").to_string();
    if !MODES.contains(&mode) {
        return Err(r#"plan_mode: state mode must be "planning", "review" or "normal""#.to_string());
    }
    if mode == "review" && call_id.is_empty() {
        return Err("plan_mode: a state in review needs the call_id of its present_plan call".to_string());
    }
    Ok((mode, plan, call_id))
}

fn check_tools<'a>(tools: &'a [Value], read_only: &[String]) -> Result<Vec<&'a Value>, String> {
    // The read-only tools, in the order of tools. Every name must be unique, and read_only must name real tools.
    let mut names: HashSet<&str> = HashSet::new();
    for tool in tools {
        let name = tool["function"]["name"].as_str().filter(|n| !n.is_empty());
        let name = name.ok_or("plan_mode: every tool needs a function name")?;
        if is_alias(name) {
            return Err(format!("plan_mode: the name \"{name}\" is kept for the plan tool"));
        }
        if !names.insert(name) {
            return Err(format!("plan_mode: two tools are named \"{name}\""));
        }
    }
    if let Some(name) = read_only.iter().find(|n| !names.contains(n.as_str())) {
        return Err(format!("plan_mode: \"{name}\" in read_only is not in tools"));
    }
    let allowed: HashSet<&str> = read_only.iter().map(String::as_str).collect();
    Ok(tools.iter().filter(|tool| allowed.contains(tool["function"]["name"].as_str().unwrap_or(""))).collect())
}

fn answer_text(approved: bool, plan: &str, feedback: &str) -> String {
    // The approved plan goes into the conversation, so the model works from the text the user saw.
    if approved {
        let notes = if feedback.is_empty() { String::new() } else { format!("\n\nThe user's notes:\n{feedback}") };
        return format!("{APPROVED}{plan}{notes}");
    }
    if feedback.is_empty() {
        return format!("{REJECTED}{NO_REASON}");
    }
    let ask = "Change the plan to answer it, then call present_plan again.";
    format!("{REJECTED}\n\nThe user's feedback:\n{feedback}\n\n{ask}")
}

fn refused_text(name: &str, usable: &[&Value]) -> String {
    // The model's tool name is quoted back, so it is clipped.
    let mut shown: String = name.chars().take(60).collect(); // code points, not bytes
    if name.chars().count() > 60 {
        shown.push_str("...");
    }
    let names = usable.iter().map(|tool| tool["function"]["name"].as_str().unwrap_or(""));
    let listed: Vec<&str> = names.chain([PRESENT_PLAN]).collect();
    format!(
        "Plan mode is on, so \"{shown}\" was not run. Until the user approves a plan, you can only use these \
         tools: {}. Research with the read-only ones, then call present_plan with your plan.",
        listed.join(", ")
    )
}

fn is_alias(name: &str) -> bool {
    ALIASES.contains(&name.to_lowercase().as_str())
}

fn read_plan(arguments: &Value, max_plan_chars: usize) -> Result<String, String> {
    // The plan text, or the reason it cannot be used. "" reads as {}, as some servers send it.
    let text = arguments.as_str().unwrap_or("");
    let parsed = if text.trim_matches(BLANK).is_empty() { Ok(json!({})) } else { serde_json::from_str(text) };
    let args: Value = parsed.unwrap_or(Value::Null); // not JSON: answered with the expected format
    let obj = args.as_object().ok_or(BAD_PLAN)?;
    let value = PLAN_KEYS.iter().find_map(|k| obj.get(*k)).unwrap_or(&Value::Null);
    let joined = match value.as_array() {
        Some(items) if items.iter().all(Value::is_string) => {
            items.iter().filter_map(Value::as_str).collect::<Vec<_>>().join("\n") // a list of lines
        }
        _ => value.as_str().unwrap_or("").to_string(),
    };
    let plan = joined.trim_matches(BLANK);
    if plan.is_empty() {
        return Err(BAD_PLAN.to_string());
    }
    let length = plan.chars().count(); // code points, not bytes
    if length > max_plan_chars {
        return Err(format!(
            "The plan is {length} characters long, but at most {max_plan_chars} are allowed. \
             Shorten it and call present_plan again."
        ));
    }
    Ok(plan.to_string())
}

fn present_plan_definition() -> Value {
    // A fresh definition each call, so a caller can change its own copy safely.
    json!({"type": "function", "function": {
        "name": PRESENT_PLAN,
        "description": DESCRIPTION,
        "parameters": {"type": "object", "properties": {
            "plan": {"type": "string", "description": "The whole plan in Markdown, as numbered steps."}
        }, "required": ["plan"]}
    }})
}
