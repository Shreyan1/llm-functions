// Test driver: reads a scenario input, runs batch with a model worker or a fake one, returns the result.
//
// Three kinds of input:
//   {tool: true, max_items?}                          the tool definition for the main model
//   {arguments, concurrency?, ...}                    each item is one model request (system + task)
//   {arguments, fake: [[key, answer]], barrier?, ...}  no model: the first key found in the task
//       picks the answer ("raise: why" fails the item); with barrier: n, n items must be in flight
//       at once before any answers, and the result gains peak_in_flight.

use serde_json::{json, Value};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{mpsc, Barrier};

#[path = "../batch.rs"]
mod batch;

// The model: (messages, tools) -> reply.
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

const WORKER_SYSTEM: &str = "You do one small task. Reply with the answer only, in plain text.";

type Ask = (Vec<Value>, mpsc::Sender<Result<Value, String>>);

pub fn run(input: &Value, llm: Llm) -> Result<Value, String> {
    let max_items = input["max_items"].as_u64().unwrap_or(10) as usize;
    if input.get("tool").is_some() {
        return Ok(batch::batch_tool(max_items));
    }
    let arguments = input["arguments"].as_str().ok_or("input.arguments must be a string")?;
    let concurrency = input["concurrency"].as_u64().unwrap_or(1) as usize;
    let max_result_chars = input["max_result_chars"].as_u64().unwrap_or(1000) as usize;
    if let Some(fake) = input["fake"].as_array() {
        return run_fake(input, fake, arguments, concurrency, max_items, max_result_chars);
    }

    // The client is not Sync, so worker threads send each request here and this thread calls the model.
    let (to_model, asks) = mpsc::channel::<Ask>();
    let worker = move |task: &str| -> Result<String, String> {
        let (back, answer) = mpsc::channel();
        let messages = vec![
            json!({"role": "system", "content": WORKER_SYSTEM}),
            json!({"role": "user", "content": task}),
        ];
        to_model.send((messages, back)).map_err(|e| e.to_string())?;
        let reply = answer.recv().map_err(|e| e.to_string())??;
        Ok(reply["message"]["content"].as_str().unwrap_or("").to_string())
    };
    std::thread::scope(|scope| {
        let running = scope.spawn(move || batch::batch(arguments, &worker, concurrency, max_items, max_result_chars));
        for (messages, back) in asks {
            if back.send(llm(&messages, &[])).is_err() {
                break; // the worker stopped waiting
            }
        }
        running.join().unwrap_or_else(|_| Err("driver: batch panicked".to_string()))
    })
}

fn run_fake(
    input: &Value,
    fake: &[Value],
    arguments: &str,
    concurrency: usize,
    max_items: usize,
    max_result_chars: usize,
) -> Result<Value, String> {
    let size = input["barrier"].as_u64().unwrap_or(0) as usize;
    let barrier = Barrier::new(size.max(1));
    let (now, peak) = (AtomicUsize::new(0), AtomicUsize::new(0));
    let worker = |task: &str| -> Result<String, String> {
        peak.fetch_max(now.fetch_add(1, Ordering::SeqCst) + 1, Ordering::SeqCst);
        if size > 0 {
            barrier.wait();
        }
        let found = fake.iter().find(|pair| task.contains(pair[0].as_str().unwrap_or("\u{0}")));
        let answer = found.and_then(|pair| pair[1].as_str()).unwrap_or("no fake answer");
        now.fetch_sub(1, Ordering::SeqCst);
        match answer.strip_prefix("raise: ") {
            Some(why) => Err(why.to_string()),
            None => Ok(answer.to_string()),
        }
    };
    let mut result = batch::batch(arguments, &worker, concurrency, max_items, max_result_chars)?;
    if size > 0 {
        result["peak_in_flight"] = json!(peak.load(Ordering::SeqCst));
    }
    Ok(result)
}
