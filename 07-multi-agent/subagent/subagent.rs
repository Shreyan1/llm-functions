// subagent - hand a self-contained task to a fresh conversation with its own tools; return only its answer.
//
//   let tools = [main_tools, vec![subagent_tool(&helper_tools)]].concat();   // what the main model sees
//   let out = subagent(arguments, &llm, &helper_tools, &run_tools, SYSTEM, 10, 4000)?;
//   messages.push(json!({"role": "tool", "tool_call_id": call["id"], "content": out["text"]}));
//
// run_tools(assistant_message) -> one tool message per call. Returns {"text", "stop_reason", "turns", "messages"}.
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};

// The model: (messages, tools) -> reply.
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;
// Runs one turn's tool calls: assistant message -> one tool message per call.
pub type RunTools<'a> = &'a dyn Fn(&Value) -> Result<Vec<Value>, String>;

const NAME: &str = "subagent";
pub const SYSTEM: &str = "You are a helper working on one task for another AI assistant. You cannot see its \
conversation and you cannot ask it or the user anything, so work from the task and your tools alone. \
When you are done, reply with your final answer as plain text and call no more tools. \
That reply is all the other assistant will see, so include every fact it needs, such as file paths, \
names, numbers and what you could not find. Keep it under 300 words.";
const WRAP_UP: &str = "You have reached your turn limit and have no tools left. Reply now with your final answer: \
what you found, and what is still unknown.";
const REPEAT_NOTE: &str = "Not run: you made this exact call in your previous turn and its result is above. \
Use that result, try something different, or give your final answer.";
const STUCK_NOTE: &str = "Not run: the same call was repeated again, so the loop stopped.";
const EMPTY_NUDGE: &str = "Your last reply was empty. Continue the task, or give your final answer.";
const RUNNER_FAILED: &str = "Not run: the tool runner failed: ";
const NO_NESTING: &str =
    "Not run: a subagent cannot start another subagent. Do the work yourself with the tools you have.";
const TASK_NAMES: [&str; 4] = ["task", "prompt", "message", "description"]; // what other tools call the task
const BAD_ARGUMENTS: &str = "subagent: the arguments must be a JSON object with a \"task\" string saying what to do, \
such as {\"task\": \"Find where the port is set and report the file and line.\"}";
const PARTIAL: &str = "[The subagent ran out of turns, so this answer may be incomplete.]\n\n";
const CUT_OFF: &str = "[The subagent's answer was cut off at its output limit.]\n\n";
const NO_ANSWER: &str = "The subagent stopped without an answer because ";

// Why a subagent gave no answer.
fn why(stop_reason: &str) -> &'static str {
    match stop_reason {
        "max_turns" => "it reached its turn limit",
        "length" => "its reply was cut off at its output limit",
        "empty" => "it gave two empty replies in a row",
        "stuck" => "it repeated the same tool call three turns running",
        "tool_error" => "its tool runner failed: ",
        _ => "",
    }
}

fn tool_name(tool: &Value) -> &str {
    tool["function"]["name"].as_str().unwrap_or("")
}

pub fn subagent_tool(tools: &[Value]) -> Value {
    let names: Vec<&str> = tools.iter().map(tool_name).filter(|n| *n != NAME).collect();
    let names = if names.is_empty() { "none".to_string() } else { names.join(", ") };
    let description = format!(
        "Hand a self-contained task to a helper that starts fresh: it cannot see this conversation. \
Use it for searches and investigations whose output you do not need to read in full. \
Write the task so it can be done without this conversation: what to find or do, which files \
or names matter, and what to report back. You get only the helper's final answer. \
The helper cannot start helpers of its own. Its tools: {}.",
        names
    );
    let task = json!({"type": "string", "description": "The whole task, with everything the helper needs."});
    let parameters = json!({"type": "object", "properties": {"task": task}, "required": ["task"]});
    json!({"type": "function", "function": {"name": NAME, "description": description, "parameters": parameters}})
}

pub fn subagent(
    arguments: &str,
    llm: Llm,
    tools: &[Value],
    run_tools: RunTools,
    system: &str,
    max_turns: usize,
    max_answer_chars: usize,
) -> Result<Value, String> {
    if max_turns < 1 {
        return Err("subagent: max_turns must be 1 or more".to_string());
    }
    if max_answer_chars < 1 {
        return Err("subagent: max_answer_chars must be 1 or more".to_string());
    }
    // 1. Read the task. A bad call is the main model's mistake, so the reply tells it how to fix it.
    let task = read_task(arguments);
    if task.is_empty() {
        return Ok(json!({"text": BAD_ARGUMENTS, "stop_reason": "bad_arguments", "turns": 0, "messages": []}));
    }

    // 2. A fresh conversation: no parent history, and no subagent tool, so it cannot start another.
    let own: Vec<Value> = tools.iter().filter(|t| tool_name(t) != NAME).cloned().collect();
    let convo = vec![json!({"role": "system", "content": system}), json!({"role": "user", "content": task})];
    run_loop(convo, llm, &own, run_tools, max_turns, max_answer_chars)
}

fn run_loop(
    mut convo: Vec<Value>,
    llm: Llm,
    tools: &[Value],
    run_tools: RunTools,
    max_turns: usize,
    cap: usize,
) -> Result<Value, String> {
    let names: Vec<&str> = tools.iter().map(tool_name).collect();
    let mut turns = 0;
    let mut last_calls: Vec<Value> = Vec::new(); // the previous turn's [name, arguments] pairs
    let mut repeats = 0;
    let mut saved: Option<Vec<Value>> = None; // the conversation before an empty-reply nudge, while one is pending
    // 3. The loop of 01-loop/agent-loop, one model call per turn, keeping the last turn for step 6.
    while turns < max_turns - 1 {
        let reply = llm(&convo, tools)?;
        turns += 1;
        let message = &reply["message"];
        let calls: Vec<Value> = message["tool_calls"].as_array().cloned().unwrap_or_default();
        let content = message["content"].as_str().unwrap_or("").trim().to_string();
        if reply["finish_reason"] == "length" {
            // calls may be cut in half, so keep only the text
            convo.push(json!({"role": "assistant", "content": content}));
            return Ok(finish(convo, "length", turns, &content, cap, ""));
        }
        if calls.is_empty() && content.is_empty() {
            // nudge once; on a second empty reply, stop and drop the nudge
            if let Some(saved) = saved {
                return Ok(finish(saved, "empty", turns, "", cap, ""));
            }
            saved = Some(convo.clone());
            convo = with_user_note(convo, EMPTY_NUDGE);
            continue;
        }
        saved = None;
        convo.push(message.clone());
        if calls.is_empty() {
            return Ok(finish(convo, "done", turns, &content, cap, ""));
        }

        // 4. The same calls as last turn: a note instead of running them; stop on the second repeat.
        let signature: Vec<Value> =
            calls.iter().map(|c| json!([c["function"]["name"], c["function"]["arguments"]])).collect();
        repeats = if signature == last_calls { repeats + 1 } else { 0 };
        last_calls = signature;
        if repeats == 2 {
            convo.extend(notes_for(&calls, STUCK_NOTE));
            return Ok(finish(convo, "stuck", turns, "", cap, ""));
        }
        if repeats == 1 {
            convo.extend(notes_for(&calls, REPEAT_NOTE));
            continue;
        }

        // 5. Run only the tools this subagent was given; answer any other call with a note.
        match run_allowed(run_tools, message, &calls, &names) {
            Ok(results) => convo.extend(results),
            Err(error) => {
                convo.extend(notes_for(&calls, &format!("{}{}", RUNNER_FAILED, error)));
                return Ok(finish(convo, "tool_error", turns, "", cap, &error));
            }
        }
    }

    last_turn(convo, llm, turns, cap)
}

// 6. The last turn has no tools, so the model must answer. After some work, say why.
fn last_turn(mut convo: Vec<Value>, llm: Llm, turns: usize, cap: usize) -> Result<Value, String> {
    if turns > 0 {
        convo = with_user_note(convo, WRAP_UP);
    }
    let reply = llm(&convo, &[])?;
    let content = reply["message"]["content"].as_str().unwrap_or("").trim().to_string(); // calls are never run
    convo.push(json!({"role": "assistant", "content": content}));
    let stop_reason = if reply["finish_reason"] == "length" {
        "length"
    } else if turns == 0 && !content.is_empty() {
        "done"
    } else {
        "max_turns"
    };
    Ok(finish(convo, stop_reason, turns + 1, &content, cap, ""))
}

// The task text, or "" when there is none. Small models often use another tool's name for it.
fn read_task(arguments: &str) -> String {
    let args: Value = serde_json::from_str(arguments).unwrap_or(Value::Null);
    for name in TASK_NAMES {
        let text = args.get(name).and_then(|v| v.as_str()).unwrap_or("").trim();
        if !text.is_empty() {
            return text.to_string();
        }
    }
    String::new()
}

// The text for the main model: the answer (clipped, marked if partial), or why there is none.
fn finish(convo: Vec<Value>, stop_reason: &str, turns: usize, answer: &str, cap: usize, error: &str) -> Value {
    let text = if answer.is_empty() {
        format!("{}{}{}. Do the task another way, or hand over a smaller one.", NO_ANSWER, why(stop_reason), error)
    } else {
        let count = answer.chars().count();
        let mut answer = answer.to_string();
        if count > cap {
            // the answer goes into the main conversation, so its size is bounded
            let kept: String = answer.chars().take(cap).collect();
            answer = format!("{}\n[... {} more characters not shown]", kept, count - cap);
        }
        let mark = match stop_reason {
            "max_turns" => PARTIAL,
            "length" => CUT_OFF,
            _ => "",
        };
        format!("{}{}", mark, answer)
    };
    json!({"text": text, "stop_reason": stop_reason, "turns": turns, "messages": convo})
}

// One tool result per call, so every call has its answer.
fn notes_for(calls: &[Value], text: &str) -> Vec<Value> {
    calls.iter().map(|c| json!({"role": "tool", "tool_call_id": c["id"], "content": text})).collect()
}

// Some chat templates reject two user messages in a row, so extend a last user message.
fn with_user_note(mut convo: Vec<Value>, note: &str) -> Vec<Value> {
    match convo.last_mut() {
        Some(last) if last["role"] == "user" => {
            last["content"] = json!(format!("{}\n\n{}", last["content"].as_str().unwrap_or(""), note));
        }
        _ => convo.push(json!({"role": "user", "content": note})),
    }
    convo
}

// Results in call order, or the error text if the runner failed or returned the wrong number.
fn run_allowed(run_tools: RunTools, message: &Value, calls: &[Value], names: &[&str]) -> Result<Vec<Value>, String> {
    let is_allowed = |c: &Value| names.contains(&c["function"]["name"].as_str().unwrap_or(""));
    let allowed: Vec<Value> = calls.iter().filter(|c| is_allowed(c)).cloned().collect();
    let mut results = Vec::new();
    if !allowed.is_empty() {
        let mut only = message.clone();
        only["tool_calls"] = json!(allowed);
        results = run_tools(&only)?;
        if results.len() != allowed.len() {
            return Err(format!(
                "subagent: run_tools must return one tool message per tool call (got {}, expected {})",
                results.len(),
                allowed.len()
            ));
        }
    }
    let mut given = results.into_iter();
    let mut out = Vec::new();
    for c in calls {
        let result = if is_allowed(c) { given.next() } else { None };
        let note = || json!({"role": "tool", "tool_call_id": c["id"], "content": not_available(c, names)});
        out.push(result.unwrap_or_else(note));
    }
    Ok(out)
}

fn not_available(call: &Value, names: &[&str]) -> String {
    let name = call["function"]["name"].as_str().unwrap_or("");
    if name == NAME {
        return NO_NESTING.to_string();
    }
    let list = if names.is_empty() { "none".to_string() } else { names.join(", ") };
    format!("Not run: there is no tool named {} here. Tools you can use: {}.", name, list)
}
