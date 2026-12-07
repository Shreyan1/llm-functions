// batch - run one instruction on each item of a list, one independent model task per item, in order.
//
//   let tool = batch_tool(10);                                       // what the main model sees
//   let out = batch(&arguments, &worker, 1, 10, 1000)?;              // worker(task) -> Ok(answer) or Err(why)
//   messages.push(json!({"role": "tool", "tool_call_id": id, "content": out["text"]}));
//
// worker must be Sync: it runs on several threads. Returns {text, stop_reason, succeeded, failed, results}.
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};
use std::collections::HashSet;
use std::sync::atomic::{AtomicUsize, Ordering};

// one item's task -> its answer, or why it failed
pub type Worker<'a> = &'a (dyn Fn(&str) -> Result<String, String> + Sync);

const NAME: &str = "batch";
const NOTE: &str = "Other helpers handle the other items, so work on this item only. Keep your answer under 150 words.";
const INSTRUCTION_NAMES: [&str; 3] = ["instruction", "task", "prompt"]; // small models borrow other tools' names
const BAD_ARGUMENTS: &str = "batch: the arguments must be a JSON object with an \"instruction\" string and an \
\"items\" list of strings, such as \
{\"instruction\": \"Say in one line what this file does.\", \"items\": [\"a.py\", \"b.py\"]}";
const EMPTY: &str = "The worker returned an empty answer.";
const LABEL_CHARS: usize = 100; // how much of each item is repeated in the summary

pub fn batch_tool(max_items: usize) -> Value {
    let description = format!(
        "Run the same instruction on each item of a list, such as each file to review or each failing test \
to explain. Each item goes to its own helper, which starts fresh and cannot see this conversation \
or the other items, so write the instruction so it can be done from the item alone. You get back \
one short answer per item, in the order given, with failures marked. At most {max_items} items per call."
    );
    let instruction = json!({"type": "string", "description": "What to do with each item."});
    let items = json!({"type": "array", "items": {"type": "string"}, "description": "The items, one per entry."});
    let parameters = json!({"type": "object", "properties": {"instruction": instruction, "items": items},
        "required": ["instruction", "items"]});
    json!({"type": "function", "function": {"name": NAME, "description": description, "parameters": parameters}})
}

pub fn batch(
    arguments: &str,
    worker: Worker,
    concurrency: usize,
    max_items: usize,
    max_result_chars: usize,
) -> Result<Value, String> {
    if concurrency < 1 {
        return Err("batch: concurrency must be 1 or more".to_string());
    }
    if max_items < 1 {
        return Err("batch: max_items must be 1 or more".to_string());
    }
    if max_result_chars < 1 {
        return Err("batch: max_result_chars must be 1 or more".to_string());
    }
    // 1. Read the instruction and the items. A bad call is the main model's to fix, so it gets text back.
    let (instruction, items, repeats) = read_arguments(arguments);
    if instruction.is_empty() || items.is_empty() {
        return Ok(stopped(BAD_ARGUMENTS.to_string(), "bad_arguments"));
    }
    // 2. Cap the total before any work starts.
    if items.len() > max_items {
        let text = format!("batch: {} items is more than the limit of {max_items}. \
Call batch again with at most {max_items} items at a time.", items.len());
        return Ok(stopped(text, "too_many"));
    }

    // 3. One self-contained task per item.
    let tasks: Vec<String> = items.iter().map(|item| format!("{instruction}\n\nItem: {item}\n\n{NOTE}")).collect();

    // 4. Run at most `concurrency` at once. Each thread takes the next item; results land by index.
    let next = AtomicUsize::new(0);
    let mut results = vec![Value::Null; items.len()];
    std::thread::scope(|scope| {
        let lane = || {
            let mut done = Vec::new();
            let mut i = next.fetch_add(1, Ordering::SeqCst);
            while i < items.len() {
                done.push((i, run_one(worker, &items[i], &tasks[i], max_result_chars)));
                i = next.fetch_add(1, Ordering::SeqCst);
            }
            done
        };
        let handles: Vec<_> = (0..concurrency.min(items.len())).map(|_| scope.spawn(lane)).collect();
        for handle in handles {
            match handle.join() {
                Ok(done) => done.into_iter().for_each(|(i, result)| results[i] = result),
                Err(panic) => std::panic::resume_unwind(panic), // a panicking worker is a bug, not a failed item
            }
        }
    });

    // 5. Summarise: counts first, then one block per item.
    let succeeded = results.iter().filter(|r| r["ok"] == true).count();
    let failed = results.len() - succeeded;
    let mut text = format!("Items run: {}. Succeeded: {succeeded}. Failed: {failed}.", results.len());
    if repeats > 0 {
        text += &format!(" Repeated items run once: {repeats}.");
    }
    for (n, r) in results.iter().enumerate() {
        let failed_mark = if r["ok"] == true { "" } else { "Failed: " };
        let (item, answer) = (r["item"].as_str().unwrap_or(""), r["text"].as_str().unwrap_or(""));
        text += &format!("\n\n[{}] {}\n{failed_mark}{answer}", n + 1, label(item));
    }
    Ok(json!({"text": text, "stop_reason": "done", "succeeded": succeeded, "failed": failed, "results": results}))
}

fn read_arguments(arguments: &str) -> (String, Vec<String>, usize) {
    // (instruction, items, repeats dropped). Blank items are dropped, and each repeat runs once.
    let args: Value = serde_json::from_str(arguments).unwrap_or(Value::Null);
    if !args.is_object() {
        return (String::new(), Vec::new(), 0);
    }
    let instruction = INSTRUCTION_NAMES.iter()
        .filter_map(|k| args[*k].as_str().map(str::trim))
        .find(|text| !text.is_empty())
        .unwrap_or("")
        .to_string();
    let mut value = args["items"].clone();
    if let Some(text) = value.as_str() {
        value = parse_list(text); // small models send the list as one string
    }
    let Some(list) = value.as_array() else {
        return (instruction, Vec::new(), 0);
    };
    let (mut items, mut seen, mut repeats) = (Vec::new(), HashSet::new(), 0);
    for v in list {
        let text = match v.as_str() {
            Some(s) => s.trim().to_string(),
            None => v.to_string().trim().to_string(),
        };
        if seen.contains(&text) {
            repeats += 1;
        } else if !text.is_empty() {
            seen.insert(text.clone());
            items.push(text);
        }
    }
    (instruction, items, repeats)
}

fn parse_list(text: &str) -> Value {
    // JSON text, or one item per line.
    match serde_json::from_str::<Value>(text) {
        Ok(parsed) if parsed.is_array() => parsed,
        _ => Value::from(text.split('\n').collect::<Vec<_>>()),
    }
}

fn run_one(worker: Worker, item: &str, task: &str, cap: usize) -> Value {
    // One item's result. A failure is recorded here and never stops the other items.
    match worker(task) {
        Err(why) => json!({"item": item, "ok": false, "text": clip(&why, cap)}),
        Ok(answer) if answer.trim().is_empty() => json!({"item": item, "ok": false, "text": EMPTY}),
        Ok(answer) => json!({"item": item, "ok": true, "text": clip(answer.trim(), cap)}),
    }
}

fn clip(text: &str, cap: usize) -> String {
    // Every answer lands in the main conversation, so each one is bounded.
    let total = text.chars().count(); // code points, not bytes
    if total <= cap {
        return text.to_string();
    }
    let kept: String = text.chars().take(cap).collect();
    format!("{kept}\n[... {} more characters not shown]", total - cap)
}

fn label(item: &str) -> String {
    // The item's first line, shortened: an item can be a whole test log.
    let short: String = item.split('\n').next().unwrap_or("").chars().take(LABEL_CHARS).collect();
    if short == item { short } else { short + "..." }
}

fn stopped(text: String, stop_reason: &str) -> Value {
    json!({"text": text, "stop_reason": stop_reason, "succeeded": 0, "failed": 0, "results": []})
}
