// loop - run the same prompt again and again on an interval until it reports done or a limit is reached.
//
//   let out = r#loop("Check whether the deploy finished.", &run, &now, &sleep, &Options::default())?;
//   let paced = Options { self_paced: true, ..Options::default() };     // the reply picks the delay
//   let out = r#loop("Watch CI on PR 42.", &run, &now, &sleep, &paced)?;
//
// run(text) -> Ok(reply text) or Err. now() -> seconds. sleep(seconds). Times are in seconds.
// Returns {"status", "runs", "failures", "reply", "error", "elapsed"}.
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};

// One run, typically one agent run: (the run's text) -> its final reply.
pub type Run<'a> = &'a dyn Fn(&str) -> Result<String, String>;
pub type Now<'a> = &'a dyn Fn() -> u64;
pub type Sleep<'a> = &'a dyn Fn(u64);

pub struct Options {
    pub interval: u64, pub min_interval: u64, pub max_interval: u64, pub max_runs: usize, pub max_seconds: u64,
    pub max_failures: usize, pub done_marker: String, pub self_paced: bool, pub note_chars: usize,
}
impl Default for Options {
    fn default() -> Self {
        Options { interval: 300, min_interval: 60, max_interval: 3600, max_runs: 100, max_seconds: 86400,
            max_failures: 3, done_marker: "LOOP_DONE".to_string(), self_paced: false, note_chars: 600 }
    }
}

const FIRST: &str = "This is the first run.";
const PREVIOUS: &str = "The previous run replied:\n";
const FAILED: &str = "The previous run failed: ";
const TRIM: &[char] = &[' ', '\t', '\r', '*', '_', '`', '.']; // small models wrap a marker in bold or backticks

pub fn r#loop(prompt: &str, run: Run, now: Now, sleep: Sleep, o: &Options) -> Result<Value, String> {
    // 1. Check the arguments, so a bad limit cannot make the loop run forever or not at all.
    if prompt.trim().is_empty() {
        return Err("loop: the prompt is empty".to_string());
    }
    if !(1 <= o.min_interval && o.min_interval <= o.interval && o.interval <= o.max_interval) {
        return Err("loop: the intervals must satisfy 1 <= min_interval <= interval <= max_interval".to_string());
    }
    if o.max_runs < 1 || o.max_seconds < 1 || o.max_failures < 1 {
        return Err("loop: max_runs, max_seconds and max_failures must be at least 1".to_string());
    }
    let marker = o.done_marker.trim_matches(TRIM);
    if marker.is_empty() || marker.contains('\n') {
        return Err("loop: done_marker must be one line of text".to_string());
    }
    let rules = rules(marker, o);
    let start = now();
    let (mut runs, mut failures, mut streak) = (0usize, 0usize, 0usize);
    let (mut note, mut reply, mut error) = (FIRST.to_string(), String::new(), String::new());

    while runs < o.max_runs {
        // 2. The same prompt each time, with only a clipped note about the previous run, never the history.
        let text = format!("{prompt}\n\n---\nThis is run {} of at most {}. {note}\n\n{rules}", runs + 1, o.max_runs);

        // 3. Run it. Runs never overlap, because the next one starts only after this one returns.
        runs += 1;
        let out = match run(&text) {
            Ok(t) if t.trim().is_empty() => Err(format!("loop: run {runs} returned an empty reply")), // thinking
            other => other,
        };

        // 4. Read the result. Enough failures in a row stop the loop, and so does a reply with the done line.
        let mut wait: Option<u64> = None;
        match out {
            Err(e) => {
                (failures, streak, error) = (failures + 1, streak + 1, e);
                note = format!("{FAILED}{}", clip(&error, o.note_chars));
                if streak >= o.max_failures {
                    return Ok(report("failed", runs, failures, &reply, &error, now().saturating_sub(start)));
                }
            }
            Ok(t) => {
                (reply, streak) = (t, 0);
                let (done, w, kept) = read_reply(&reply, marker);
                if done {
                    return Ok(report("done", runs, failures, &reply, &error, now().saturating_sub(start)));
                }
                wait = w;
                let clipped = clip(&kept, o.note_chars);
                note = format!("{PREVIOUS}{}", if clipped.is_empty() { "(no text)" } else { &clipped });
            }
        }

        // 5. Pick the delay: the reply's WAIT clamped to the bounds when self-paced, else the interval.
        let delay = match wait {
            Some(w) if o.self_paced => w.clamp(o.min_interval, o.max_interval),
            _ => o.interval,
        };
        if runs >= o.max_runs {
            break;
        }
        // 6. Stop rather than sleep if the next run would start at or after the time limit.
        if now().saturating_sub(start) + delay >= o.max_seconds {
            return Ok(report("max_time", runs, failures, &reply, &error, now().saturating_sub(start)));
        }
        sleep(delay);
    }
    Ok(report("max_runs", runs, failures, &reply, &error, now().saturating_sub(start)))
}

fn rules(marker: &str, o: &Options) -> String {
    let mut text = format!("When the task is finished, or there is nothing left to watch, end your reply with a \
line that says only {marker}.");
    if o.self_paced {
        text += &format!("\nOtherwise end your reply with a line that says WAIT and the number of seconds until the \
next run, a whole number from {} to {}, for example WAIT {}. Wait less while things are changing and longer while \
nothing is.", o.min_interval, o.max_interval, o.interval);
    }
    text
}

fn read_reply(reply: &str, marker: &str) -> (bool, Option<u64>, String) {
    // A control line is the whole line, so "I will say LOOP_DONE later" does not stop the loop.
    let (mut done, mut wait, mut kept) = (false, None, Vec::new());
    for line in reply.split('\n') {
        let bare = line.trim_matches(TRIM);
        let head: String = bare.chars().take(5).collect();
        let is_wait = head.to_lowercase() == "wait ";
        let digits: String = if is_wait { bare.chars().skip(5).collect() } else { String::new() };
        if bare == marker {
            done = true;
        } else if (1..=7).contains(&digits.len()) && digits.chars().all(|c| c.is_ascii_digit()) {
            // strict: "WAIT 5m" or "WAIT soon" is ordinary text; the last good line decides
            wait = Some(digits.bytes().fold(0u64, |n, b| n * 10 + u64::from(b - b'0')));
        } else {
            kept.push(line);
        }
    }
    (done, wait, kept.join("\n").trim().to_string())
}

fn clip(text: &str, limit: usize) -> String {
    let total = text.chars().count(); // code points, not bytes
    if total <= limit {
        return text.to_string();
    }
    let kept: String = text.chars().take(limit).collect();
    format!("{kept}\n[... {} more characters not shown]", total - limit)
}

fn report(status: &str, runs: usize, failures: usize, reply: &str, error: &str, elapsed: u64) -> Value {
    json!({"status": status, "runs": runs, "failures": failures, "reply": reply, "error": error, "elapsed": elapsed})
}
