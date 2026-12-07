// agent_loop - call the model, run the tools it asks for, repeat until it is done.
//
//   let out = agent_loop(&messages, &llm, &tools, &run_tools, 20, None)?;
//   println!("{} {}", out["stop_reason"], out["messages"][0]["content"]);
//   let messages = out["messages"].as_array().cloned().unwrap_or_default();   // valid to send again
//
// llm(messages, tools) -> {"message", "finish_reason"}; empty tools = none. run_tools(assistant_message) -> one tool
// message per call. before_turn(messages) runs before every model call. Returns {"messages", "stop_reason", "turns"}.
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};

// The model: (messages, tools) -> reply.
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;
// Runs one turn's tool calls: assistant message -> one tool message per call.
pub type RunTools<'a> = &'a dyn Fn(&Value) -> Result<Vec<Value>, String>;
// Rewrites the conversation before every model call.
pub type BeforeTurn<'a> = &'a dyn Fn(Vec<Value>) -> Vec<Value>;

const REPEAT_NOTE: &str = "Not run: you made this exact call in your previous turn and its result is above. \
Use that result, try something different, or give your final answer.";
const STUCK_NOTE: &str = "Not run: the same call was repeated again, so the loop stopped.";
const EMPTY_NUDGE: &str = "Your last reply was empty. Continue the task, or give your final answer.";
const RUNNER_FAILED: &str = "Not run: the tool runner failed: ";

pub fn agent_loop(
    messages: &[Value],
    llm: Llm,
    tools: &[Value],
    run_tools: RunTools,
    max_turns: usize,
    before_turn: Option<BeforeTurn>,
) -> Result<Value, String> {
    let mut convo: Vec<Value> = messages.to_vec();
    let mut turns = 0;
    let mut last_calls: Vec<Value> = Vec::new(); // the previous turn's [name, arguments] pairs
    let mut repeats = 0; // how many turns in a row repeated the turn before
    let mut saved: Option<Vec<Value>> = None; // the conversation before an empty-reply nudge, while one is pending

    // 1. Stop before calling the model if the turn budget is spent.
    while turns < max_turns {
        if let Some(hook) = before_turn {
            convo = hook(convo);
        }

        // 2. Call the model. Its errors propagate: the caller still has its own messages.
        let reply = llm(&convo, tools)?;
        turns += 1;
        let message = &reply["message"];
        let calls: Vec<Value> = message["tool_calls"].as_array().cloned().unwrap_or_default();
        let content = message["content"].as_str().unwrap_or("");

        // 3. Cut off by the output limit: the call arguments are likely incomplete, so keep only the text.
        if reply["finish_reason"] == "length" {
            convo.push(json!({"role": "assistant", "content": content}));
            return Ok(finish(convo, "length", turns));
        }

        // 4. Empty reply (often a thinking model that put everything into its reasoning).
        //    Nudge once; on a second empty reply stop and drop the nudge again.
        if calls.is_empty() && content.trim().is_empty() {
            if let Some(saved) = saved {
                return Ok(finish(saved, "empty", turns));
            }
            saved = Some(convo.clone());
            convo = with_nudge(convo);
            continue;
        }
        saved = None;

        // 5. No tool calls: this is the final answer.
        convo.push(message.clone());
        if calls.is_empty() {
            return Ok(finish(convo, "done", turns));
        }

        // 6. The same calls as last turn: answer with a note instead of running them; stop on the second repeat.
        let signature: Vec<Value> =
            calls.iter().map(|c| json!([c["function"]["name"], c["function"]["arguments"]])).collect();
        repeats = if signature == last_calls { repeats + 1 } else { 0 };
        last_calls = signature;
        if repeats == 2 {
            convo.extend(notes_for(&calls, STUCK_NOTE));
            return Ok(finish(convo, "stuck", turns));
        }
        if repeats == 1 {
            convo.extend(notes_for(&calls, REPEAT_NOTE));
            continue;
        }

        // 7. Run the tools. If the runner fails, answer every call with the error so the conversation stays valid.
        match run_checked(run_tools, message, calls.len()) {
            Ok(results) => convo.extend(results),
            Err(error) => return Ok(tool_failed(convo, &calls, &error, turns)),
        }
    }

    Ok(finish(convo, "max_turns", turns))
}

fn finish(convo: Vec<Value>, stop_reason: &str, turns: usize) -> Value {
    json!({"messages": convo, "stop_reason": stop_reason, "turns": turns})
}

// One tool result per call, so every call has its answer.
fn notes_for(calls: &[Value], text: &str) -> Vec<Value> {
    calls.iter().map(|c| json!({"role": "tool", "tool_call_id": c["id"], "content": text})).collect()
}

// Some chat templates reject two user messages in a row, so extend a last user message.
fn with_nudge(mut convo: Vec<Value>) -> Vec<Value> {
    match convo.last_mut() {
        Some(last) if last["role"] == "user" => {
            last["content"] = json!(format!("{}\n\n{}", last["content"].as_str().unwrap_or(""), EMPTY_NUDGE));
        }
        _ => convo.push(json!({"role": "user", "content": EMPTY_NUDGE})),
    }
    convo
}

// Returns the results, or the error text if the runner failed or returned the wrong number of results.
fn run_checked(run_tools: RunTools, message: &Value, expected: usize) -> Result<Vec<Value>, String> {
    let results = run_tools(message)?;
    if results.len() != expected {
        return Err(format!(
            "agent_loop: run_tools must return one tool message per tool call (got {}, expected {})",
            results.len(),
            expected
        ));
    }
    Ok(results)
}

// The runner failed: answer every call with the error, so the conversation stays valid.
fn tool_failed(mut convo: Vec<Value>, calls: &[Value], error: &str, turns: usize) -> Value {
    convo.extend(notes_for(calls, &format!("{}{}", RUNNER_FAILED, error)));
    let mut out = finish(convo, "tool_error", turns);
    out["error"] = json!(error);
    out
}
