// headless - run one agent task with no person present: refuse what needs approval, enforce limits, report as JSON.
//
//   let run_agent = |m: &[Value], llm: Llm, run: RunTools| agent_loop(m, llm, &tools, run, 1000, None);
//   let out = headless(&messages, &run_agent, &llm, &run_tools, &permission, &clock, &Options::default())?;
//   println!("{}", out); std::process::exit(out["exit_code"].as_i64().unwrap_or(1) as i32);
//
// run_agent(messages, llm, run_tools) -> {"stop_reason", ...}. permission(name, arguments) -> "allow"|"ask"|"deny".
// Returns {"status", "exit_code", "final", "turns", "seconds", "refused", "error"}. on_event(event) gets each event.
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};
// rule: allow R9 because the guarded model and tool runner are Fn closures that share the run's counters
use std::cell::RefCell;

// The model: (messages, tools) -> reply.
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;
// Runs one turn's tool calls: assistant message -> one tool message per call.
pub type RunTools<'a> = &'a dyn Fn(&Value) -> Result<Vec<Value>, String>;
// Runs the agent with the model and tool runner it is given: -> {"stop_reason", ...}.
pub type RunAgent<'a> = &'a dyn Fn(&[Value], Llm, RunTools) -> Result<Value, String>;
// Decides one call: (name, arguments) -> "allow", "ask" or "deny".
pub type Permission<'a> = &'a dyn Fn(&str, &str) -> Result<String, String>;
// Seconds from any fixed point, such as a monotonic clock.
pub type Clock<'a> = &'a dyn Fn() -> f64;

pub struct Options<'a> {
    pub max_turns: usize,
    pub max_seconds: f64,
    pub max_refusals: usize,
    pub on_event: Option<&'a dyn Fn(&Value)>,
}

impl Default for Options<'_> {
    fn default() -> Self { Options { max_turns: 50, max_seconds: 600.0, max_refusals: 3, on_event: None } }
}

struct State {
    turns: usize,
    stop: Option<String>,
    final_text: String,
    refused: Vec<Value>,
    in_a_row: usize,
}

const ASK_REFUSAL: &str = "Not run: this call needs a person's approval, and no one is present to give it in this \
unattended run. Do not ask again. Try another way that needs no approval, \
or finish with what you have.";
const DENY_REFUSAL: &str = "Not run: this call is not allowed in this run. \
Try another way, or finish with what you have.";
// The exit code for each status. 2 is left out because shells and argument parsers use it for bad usage.
const EXIT_CODES: [(&str, i64); 6] =
    [("done", 0), ("error", 1), ("max_turns", 3), ("timeout", 4), ("blocked", 5), ("incomplete", 6)];
const STOP_TEXT: [(&str, &str); 3] = [("max_turns", "the turn limit was reached"),
    ("timeout", "the time limit was reached"), ("blocked", "too many tool calls in a row were refused")];
const MAX_EVENT_CHARS: usize = 200; // text and arguments in events and in the refused list are cut to this many

pub fn headless(
    messages: &[Value],
    run_agent: RunAgent,
    llm: Llm,
    run_tools: RunTools,
    permission: Permission,
    clock: Clock,
    options: &Options,
) -> Result<Value, String> {
    // 1. Reject arguments that would give a wrong result.
    if messages.is_empty() {
        return Err("headless: messages must not be empty".to_string());
    }
    let bad_seconds = options.max_seconds.is_nan() || options.max_seconds <= 0.0;
    if options.max_turns < 1 || bad_seconds || options.max_refusals < 1 {
        return Err("headless: max_turns, max_seconds and max_refusals must be positive".to_string());
    }
    let emit = |event: Value| options.on_event.map_or((), |on_event| on_event(&event));
    let start = clock();
    // rule: allow R9 because the guarded model and tool runner are Fn closures that share the run's counters
    let state = RefCell::new(State { turns: 0, stop: None, final_text: String::new(), refused: vec![], in_a_row: 0 });

    // 2. The model as the agent sees it: the limits are checked before every call, and each turn is an event.
    let guarded_llm = |convo: &[Value], tools: &[Value]| -> Result<Value, String> {
        let elapsed = clock() - start;
        let mut s = state.borrow_mut();
        if s.stop.is_none() && s.turns >= options.max_turns {
            s.stop = Some("max_turns".to_string());
        }
        if s.stop.is_none() && elapsed >= options.max_seconds {
            s.stop = Some("timeout".to_string());
        }
        if let Some(stop) = &s.stop {
            return Err(format!("headless: stopped ({})", stop));
        }
        drop(s);
        let reply = llm(convo, tools)?;
        let text = reply["message"]["content"].as_str().unwrap_or("").to_string();
        let calls = reply["message"]["tool_calls"].as_array().map_or(0, |c| c.len());
        let mut s = state.borrow_mut();
        s.turns += 1;
        if !text.trim().is_empty() {
            s.final_text = text.clone();
        }
        emit(json!({"type": "turn", "turn": s.turns, "seconds": elapsed as u64, "text": clip(&text),
            "tool_calls": calls, "finish_reason": reply["finish_reason"]}));
        Ok(reply)
    };

    // 3. The tool runner as the agent sees it: "ask" and "deny" become refusals the model can read.
    let guarded_tools =
        |message: &Value| answer_calls(message, permission, run_tools, &state, options.max_refusals, &emit);

    // 4. Run the agent. An error from the model or the agent ends the run; it does not escape.
    let (out, error) =
        run_agent(messages, &guarded_llm, &guarded_tools).map_or_else(|e| (Value::Null, Some(e)), |out| (out, None));

    // 5. Decide the status: a limit first, then an error, then what the agent reported.
    let s = state.into_inner();
    let (status, error) = decide(s.stop, &out, error)?;

    // 6. One machine-readable report, also sent as the last event.
    let code = EXIT_CODES.iter().find(|(name, _)| *name == status).map_or(1, |(_, c)| *c);
    let report = json!({"status": status, "exit_code": code, "final": s.final_text, "turns": s.turns,
        "seconds": (clock() - start) as u64, "refused": s.refused, "error": error});
    let mut event = json!({"type": "result"});
    if let (Some(e), Some(r)) = (event.as_object_mut(), report.as_object()) {
        e.extend(r.clone());
    }
    emit(event);
    Ok(report)
}

// Asks permission for each call, runs the allowed ones, and answers every call in the order it was made.
fn answer_calls(
    message: &Value,
    permission: Permission,
    run_tools: RunTools,
    // rule: allow R9 because the guarded model and tool runner are Fn closures that share the run's counters
    state: &RefCell<State>,
    max_refusals: usize,
    emit: &dyn Fn(Value),
) -> Result<Vec<Value>, String> {
    let (mut allowed, mut answers): (Vec<Value>, Vec<Option<Value>>) = (vec![], vec![]);
    for call in message["tool_calls"].as_array().cloned().unwrap_or_default() {
        let name = call["function"]["name"].as_str().unwrap_or("");
        let arguments = call["function"]["arguments"].as_str().unwrap_or("");
        let mut decision = permission(name, arguments)?;
        if decision != "allow" && decision != "ask" {
            decision = "deny".to_string(); // anything unknown is refused
        }
        let (turn, shown) = (state.borrow().turns, clip(arguments));
        emit(json!({"type": "tool", "turn": turn, "name": name, "arguments": shown, "decision": decision}));
        let mut s = state.borrow_mut();
        if decision == "allow" {
            s.in_a_row = 0;
            allowed.push(call);
            answers.push(None);
            continue;
        }
        s.in_a_row += 1;
        s.refused.push(json!({"name": name, "arguments": shown, "decision": decision}));
        let text = if decision == "ask" { ASK_REFUSAL } else { DENY_REFUSAL };
        answers.push(Some(json!({"role": "tool", "tool_call_id": call["id"], "content": text})));
    }
    if state.borrow().in_a_row >= max_refusals {
        state.borrow_mut().stop = Some("blocked".to_string()); // the next model call stops the run
    }
    let mut only = message.clone(); // the message with only the allowed calls, for the caller's tool runner
    only["tool_calls"] = Value::Array(allowed.clone());
    let results = if allowed.is_empty() { vec![] } else { run_tools(&only)? };
    if results.len() != allowed.len() {
        return Err("headless: run_tools must return one tool message per call it is given".to_string());
    }
    let mut ran = results.into_iter();
    Ok(answers.into_iter().filter_map(|a| a.or_else(|| ran.next())).collect())
}

// Returns (status, error text or None).
fn decide(stop: Option<String>, out: &Value, error: Option<String>) -> Result<(String, Option<String>), String> {
    if let Some(stop) = stop {
        let text = STOP_TEXT.iter().find(|(name, _)| *name == stop).map_or("", |(_, t)| *t).to_string();
        return Ok((stop, Some(text)));
    }
    if let Some(error) = error {
        return Ok(("error".to_string(), Some(error)));
    }
    let Some(stop_reason) = out["stop_reason"].as_str() else {
        return Err("headless: run_agent must return {\"stop_reason\": str}".to_string());
    };
    if let Some(error) = out["error"].as_str() {
        return Ok(("error".to_string(), Some(error.to_string())));
    }
    if stop_reason == "done" {
        return Ok(("done".to_string(), None));
    }
    Ok(("incomplete".to_string(), Some(format!("the agent stopped before finishing ({})", stop_reason))))
}

fn clip(text: &str) -> String {
    let cut: String = text.chars().take(MAX_EVENT_CHARS).collect();
    if cut.len() == text.len() { cut } else { cut + "..." }
}
