// Test driver: reads a scenario input, runs loop with a fake clock, returns the result.
//
// Each run is one model call. If "statuses" is given, run n sees statuses[n] (the last one repeats)
// as a system message, standing in for the build or deploy being watched.

use serde_json::{json, Value};
// rule: allow R9 because the fake clock is shared by now, sleep and run, which are all Fn
use std::cell::{Cell, RefCell};

#[path = "../loop.rs"]
mod r#loop;

// the model: (messages, tools) -> reply
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

pub fn run(input: &Value, llm: Llm) -> Result<Value, String> {
    let prompt = input["prompt"].as_str().ok_or("input.prompt must be a string")?;
    let statuses = input["statuses"].as_array().cloned().unwrap_or_default();
    // rule: allow R9 because the fake clock is shared by now, sleep and run, which are all Fn
    let (clock, calls) = (Cell::new(input["start"].as_u64().unwrap_or(1000)), Cell::new(0usize));
    // rule: allow R9 because the fake clock is shared by now, sleep and run, which are all Fn
    let slept = RefCell::new(vec![]);
    let num = |key: &str, default: u64| input[key].as_u64().unwrap_or(default);

    let run_once = |text: &str| -> Result<String, String> {
        calls.set(calls.get() + 1);
        clock.set(clock.get() + num("run_seconds", 30)); // each run takes this long on the fake clock
        let mut messages = vec![json!({"role": "user", "content": text})];
        if !statuses.is_empty() {
            let status = statuses[calls.get().min(statuses.len()) - 1].as_str().unwrap_or("");
            messages.insert(0, json!({"role": "system", "content": format!("The latest build status is: {status}")}));
        }
        let reply = llm(&messages, &[])?;
        Ok(reply["message"]["content"].as_str().unwrap_or("").to_string())
    };
    let now = || clock.get();
    let sleep = |seconds: u64| {
        slept.borrow_mut().push(seconds);
        clock.set(clock.get() + seconds);
    };
    let options = r#loop::Options {
        interval: num("interval", 300),
        min_interval: num("min_interval", 60),
        max_interval: num("max_interval", 3600),
        max_runs: num("max_runs", 100) as usize,
        max_seconds: num("max_seconds", 86400),
        max_failures: num("max_failures", 3) as usize,
        done_marker: input["done_marker"].as_str().unwrap_or("LOOP_DONE").to_string(),
        self_paced: input["self_paced"].as_bool().unwrap_or(false),
        note_chars: num("note_chars", 600) as usize,
    };
    let mut result = r#loop::r#loop(prompt, &run_once, &now, &sleep, &options)?;
    result["slept"] = json!(slept.borrow().clone());
    Ok(result)
}
