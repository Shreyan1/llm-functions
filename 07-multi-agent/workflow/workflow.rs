// workflow - run a fixed plan of steps in order, each a fresh model task that can use earlier results by name.
//
//   let plan = json!([{"name": "find", "task": "Find where the port is set. Report the file and line."},
//                     {"name": "verify", "task": "Check this claim by reading the file: {find}", "check": true}]);
//   let out = workflow(plan.as_array().unwrap_or(&vec![]), &run_step, 10, 4000)?;   // run_step(name, task)
//
// run_step returns Err to fail a step. Returns {"results", "stop_reason", "stopped_at", "report"}.
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};
use std::collections::HashMap;

// Runs one step as a fresh task: (step name, filled-in task) -> the step's answer as text.
pub type RunStep<'a> = &'a dyn Fn(&str, &str) -> Result<String, String>;

const CHECK_NOTE: &str =
    "\n\nThis step is a check. Start your reply with PASS or FAIL, then give the reason in one or two sentences.";
const DONE: &str = "All steps ran.";

// Why the run stopped, for the report.
fn why(stop_reason: &str) -> &'static str {
    match stop_reason {
        "check_failed" => "the check failed",
        "check_unclear" => "the check did not start or end with PASS or FAIL",
        _ => "the step failed: ",
    }
}

fn name_char(c: char) -> bool {
    c.is_ascii_alphanumeric() || c == '_' || c == '-'
}

pub fn workflow(steps: &[Value], run_step: RunStep, max_steps: usize, max_carry_chars: usize) -> Result<Value, String> {
    // 1. Check the whole plan before any step runs.
    check_plan(steps, max_steps, max_carry_chars)?;
    let mut results: Vec<Value> = Vec::new();
    let mut texts: HashMap<&str, String> = HashMap::new(); // step name -> its full answer
    for (i, step) in steps.iter().enumerate() {
        // 2. Fill in earlier results by name, each clipped so no step's task grows without limit.
        let name = step["name"].as_str().unwrap_or("");
        let mut task = fill(step["task"].as_str().unwrap_or(""), &texts, max_carry_chars);
        let is_check = step["check"] == true;
        if is_check {
            task += CHECK_NOTE;
        }

        // 3. Run the step as its own fresh task. A failure stops the run; earlier results are kept.
        let text = match run_step(name, &task) {
            Ok(text) => text.trim().to_string(),
            Err(e) => return Ok(stop(steps, i, results, "step_error", &e, max_carry_chars)),
        };
        if text.is_empty() {
            // a blank answer would be carried into later steps as if it were a result
            return Ok(stop(steps, i, results, "step_error", "it returned no text", max_carry_chars));
        }
        let verdict = if is_check { json!(read_verdict(&text)) } else { Value::Null };
        results.push(json!({"name": name, "text": text, "verdict": verdict}));
        texts.insert(name, text);

        // 4. A check that fails, or gives no clear verdict, stops the run.
        if verdict == "fail" {
            return Ok(stop(steps, i, results, "check_failed", "", max_carry_chars));
        }
        if verdict == "unclear" {
            return Ok(stop(steps, i, results, "check_unclear", "", max_carry_chars));
        }
    }
    Ok(json!({"results": results, "stop_reason": "done", "stopped_at": null, "report": DONE}))
}

// Every mistake in the plan is found here, so a bad plan never runs half-way.
fn check_plan(steps: &[Value], max_steps: usize, max_carry_chars: usize) -> Result<(), String> {
    if max_steps < 1 {
        return Err("workflow: max_steps must be 1 or more".to_string());
    }
    if max_carry_chars < 1 {
        return Err("workflow: max_carry_chars must be 1 or more".to_string());
    }
    if steps.is_empty() {
        return Err("workflow: the plan has no steps".to_string());
    }
    if steps.len() > max_steps {
        return Err(format!("workflow: the plan has {} steps, more than max_steps ({max_steps})", steps.len()));
    }
    let mut place: HashMap<&str, usize> = HashMap::new(); // step name -> its index
    for (i, step) in steps.iter().enumerate() {
        let at = format!("workflow: step {}", i + 1);
        let (Some(name), Some(task)) = (step["name"].as_str(), step["task"].as_str()) else {
            return Err(format!("{at} must be an object with a \"name\" string and a \"task\" string"));
        };
        if name.is_empty() || !name.chars().all(name_char) {
            return Err(format!("{at} name \"{name}\" may use only letters, digits, _ and -"));
        }
        if task.trim().is_empty() {
            return Err(format!("{at} (\"{name}\") has a blank task"));
        }
        if !step["check"].is_null() && !step["check"].is_boolean() {
            return Err(format!("{at} (\"{name}\") \"check\" must be true or false"));
        }
        if place.insert(name, i).is_some() {
            return Err(format!("workflow: two steps are named \"{name}\""));
        }
    }
    // Steps run in list order and may only use results from before them, so a cycle cannot occur.
    for (i, step) in steps.iter().enumerate() {
        let at = format!("workflow: step {} (\"{}\") refers to {{", i + 1, step["name"].as_str().unwrap_or(""));
        for (_, _, reference) in references(step["task"].as_str().unwrap_or("")) {
            match place.get(reference) {
                None => return Err(format!("{at}{reference}}}, but no step has that name")),
                Some(&j) if j == i => return Err(format!("{at}{reference}}}, its own result")),
                Some(&j) if j > i => {
                    return Err(format!(
                        "{at}{reference}}}, a later step. A step can use only the results of steps before it"
                    ))
                }
                Some(_) => {}
            }
        }
    }
    Ok(())
}

// (start, end, name) of each {name} in the task, as byte offsets. Braces around anything else are plain text.
fn references(task: &str) -> Vec<(usize, usize, &str)> {
    let mut found = Vec::new();
    let mut i = 0;
    while i < task.len() {
        let start = task[i..].find('{').map(|j| i + j);
        let end = start.and_then(|s| task[s + 1..].find('}').map(|j| s + 1 + j));
        let (Some(start), Some(end)) = (start, end) else {
            break;
        };
        let name = &task[start + 1..end];
        if !name.is_empty() && name.chars().all(name_char) {
            found.push((start, end + 1, name));
            i = end + 1;
        } else {
            i = start + 1; // "{a {b}": the name may start at a later brace
        }
    }
    found
}

// The task with each {name} replaced by that step's answer, clipped to cap characters.
fn fill(task: &str, texts: &HashMap<&str, String>, cap: usize) -> String {
    let mut out = String::new();
    let mut last = 0;
    for (start, end, name) in references(task) {
        out += &task[last..start];
        out += &clip(texts.get(name).map_or("", |t| t.as_str()), cap);
        last = end;
    }
    out + &task[last..]
}

fn clip(text: &str, cap: usize) -> String {
    let total = text.chars().count(); // code points, not bytes
    if total <= cap {
        return text.to_string();
    }
    let kept: String = text.chars().take(cap).collect();
    format!("{kept}\n[... {} more characters not shown]", total - cap)
}

// "pass" or "fail" from the first word, else from the last word; small models often reason first.
fn read_verdict(text: &str) -> &'static str {
    let mut words = text.split_whitespace();
    let (first, last) = (words.next().unwrap_or(""), words.next_back().unwrap_or(""));
    for word in [first, last] {
        let letters: String = word.chars().filter(|c| c.is_ascii_alphabetic()).collect(); // "**PASS**:" -> "PASS"
        match letters.to_ascii_lowercase().as_str() {
            "pass" => return "pass",
            "fail" => return "fail",
            _ => {}
        }
    }
    "unclear"
}

// The result when a step stops the run: what ran, where it stopped, and why, in one report.
fn stop(steps: &[Value], i: usize, results: Vec<Value>, stop_reason: &str, error: &str, cap: usize) -> Value {
    let name = steps[i]["name"].as_str().unwrap_or("");
    let rest: Vec<&str> = steps[i + 1..].iter().map(|s| s["name"].as_str().unwrap_or("")).collect();
    let not_run = if rest.is_empty() { "none".to_string() } else { rest.join(", ") };
    let mut report = format!(
        "Stopped at step {} of {} (\"{name}\") because {}{}. Steps not run: {not_run}.",
        i + 1,
        steps.len(),
        why(stop_reason),
        error.trim_end_matches('.')
    );
    if stop_reason != "step_error" {
        let said = results.last().and_then(|r| r["text"].as_str()).unwrap_or("");
        report += &format!("\n\nThe check said:\n{}", clip(said, cap));
    }
    json!({"results": results, "stop_reason": stop_reason, "stopped_at": name, "report": report})
}
