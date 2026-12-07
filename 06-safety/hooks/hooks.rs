// hooks - run the user's shell commands before or after a tool call, and turn what they report into a decision.
//
//   let hooks = vec![json!({"event": "PreToolUse", "matcher": "shell", "command": "sh .agent/no-push.sh"})];
//   let verdict = run_hooks("PreToolUse", name, arguments, &hooks, "/home/me/project", None, 10000)?;
//   // "block": do not run the tool, send verdict["reason"] back as its result
//
// Returns {"decision": "continue" | "block", "reason", "context", "notes", "ran"}, or Err with a text. POSIX only.
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};
use std::io::{ErrorKind, Read, Write};
use std::os::unix::process::{CommandExt, ExitStatusExt};
use std::path::Path;
use std::process::{Command, Stdio};
use std::sync::mpsc;
use std::time::{Duration, Instant};

const EVENTS: [&str; 2] = ["PreToolUse", "PostToolUse"];
const MAX_HOOKS: usize = 20; // each hook is a process on every tool call, so a longer list is surely a mistake
const DEFAULT_TIMEOUT: u64 = 60; // seconds
const MAX_TIMEOUT: u64 = 600;
const BLOCK_CODE: i32 = 2; // the exit code that blocks, as Claude Code, Codex CLI and Gemini CLI document it
const GRACE: Duration = Duration::from_secs(1); // how long to wait for the pipes to close once the hook has ended
const POLL: Duration = Duration::from_millis(10); // how often to ask whether the hook has ended
const CHUNK: usize = 65536;
const SPACE: &[char] = &[' ', '\t', '\r', '\n'];
const NO_REASON: &str = "A {} hook blocked this and gave no reason.";
const CUT: &str = "\n[... cut at {} bytes]";
const SHAPE: &str = concat!("hook {} must be {\"event\": \"PreToolUse\" or \"PostToolUse\", \"command\": text, ",
    "\"matcher\": text (optional), \"timeout\": 1 to 600 seconds (optional)}");

type Output = (String, bool); // the text kept, and whether more arrived than was kept

pub fn run_hooks(event: &str, tool_name: &str, arguments: &str, hooks: &[Value], cwd: &str, result: Option<&str>,
    max_bytes: usize) -> Result<Value, String> {
    // 1. Check the arguments and every hook, so a typo fails at once and not only when its tool comes up.
    if !EVENTS.contains(&event) {
        return Err("run_hooks: event must be \"PreToolUse\" or \"PostToolUse\"".to_string());
    }
    if event == "PostToolUse" && result.is_none() {
        return Err("run_hooks: a PostToolUse event needs the tool's result as text".to_string());
    }
    if max_bytes < 1 {
        return Err("run_hooks: max_bytes must be at least 1".to_string());
    }
    if hooks.len() > MAX_HOOKS {
        return Err(format!("run_hooks: at most {} hooks are allowed, not {}", MAX_HOOKS, hooks.len()));
    }
    for (i, hook) in hooks.iter().enumerate() {
        check_hook(i + 1, hook)?;
    }
    if !Path::new(cwd).is_dir() {
        return Err(format!("run_hooks: the directory {} does not exist", cwd));
    }

    // 2. The event as one JSON object, sent to every hook on its stdin.
    let data = event_json(event, tool_name, arguments, result.unwrap_or("")).into_bytes();

    // 3. Pick the hooks for this event whose matcher fits the tool, in list order.
    let (mut contexts, mut notes, mut ran) = (Vec::new(), Vec::new(), 0);
    for (i, hook) in hooks.iter().enumerate() {
        if hook["event"] != event || !matches(hook["matcher"].as_str().unwrap_or(""), tool_name) {
            continue;
        }
        ran += 1;
        // 4. Run each one with the event on stdin, a timeout, and its output capped.
        let command = hook["command"].as_str().unwrap_or("");
        let timeout = hook["timeout"].as_u64().unwrap_or(DEFAULT_TIMEOUT);
        let (code, out, err) = run_command(command, &data, cwd, timeout, max_bytes);
        // 5. Judge what it did. Exit code 2 or a JSON block ends the run; context is kept; failures are noted.
        let label = format!("hook {} (\"{}\")", i + 1, command);
        let (reason, context, note) = judge(event, &label, timeout, code, &out, &err, max_bytes);
        contexts.extend(Some(context).filter(|c| !c.is_empty()));
        notes.extend(Some(note).filter(|n| !n.is_empty()));
        if !reason.is_empty() {
            return Ok(verdict("block", &reason, &contexts, &notes, ran));
        }
    }
    Ok(verdict("continue", "", &contexts, &notes, ran))
}

fn check_hook(number: usize, hook: &Value) -> Result<(), String> {
    let event_ok = hook["event"].as_str().is_some_and(|e| EVENTS.contains(&e));
    let command_ok = hook["command"].as_str().is_some_and(|c| !c.trim_matches(SPACE).is_empty());
    let matcher_ok = hook.get("matcher").map_or(true, Value::is_string);
    let timeout = hook.get("timeout").map_or(Some(DEFAULT_TIMEOUT), Value::as_u64);
    let timeout_ok = timeout.is_some_and(|t| (1..=MAX_TIMEOUT).contains(&t));
    if hook.is_object() && event_ok && command_ok && matcher_ok && timeout_ok {
        return Ok(());
    }
    Err(format!("run_hooks: {}", SHAPE.replacen("{}", &number.to_string(), 1)))
}

fn event_json(event: &str, tool_name: &str, arguments: &str, result: &str) -> String {
    // Arguments that form a JSON object go in as the model wrote them; anything else goes in as a string.
    let text = arguments.trim_matches(SPACE);
    let text = if text.is_empty() { "{}" } else { text }; // some local models send "" for a tool without arguments
    let is_object = serde_json::from_str::<Value>(text).is_ok_and(|v| v.is_object());
    let tool_input = if is_object { text.to_string() } else { as_json(arguments) };
    let body = format!("{{\"hook_event_name\":{},\"tool_name\":{},\"tool_input\":{}", as_json(event),
        as_json(tool_name), tool_input);
    if event != "PostToolUse" {
        return body + "}";
    }
    format!("{},\"tool_response\":{}}}", body, as_json(result))
}

fn matches(matcher: &str, tool_name: &str) -> bool {
    // "" or "*" is every tool, "a|b" is either name, and a name ending in * matches by prefix, as in "mcp__*".
    if matcher.is_empty() || matcher == "*" {
        return true;
    }
    matcher.split('|').any(|name| tool_name == name
        || name.strip_suffix('*').is_some_and(|prefix| tool_name.starts_with(prefix)))
}

fn judge(event: &str, label: &str, timeout: u64, code: Option<i32>, out: &Output, err: &Output,
    max_bytes: usize) -> (String, String, String) {
    // (block reason, context, note) for one hook. Only exit code 2 or a "block" decision stops the tool.
    let note = |text: String| (String::new(), String::new(), text);
    let Some(code) = code else {
        return note(format!("{} took longer than its {}-second timeout and was stopped, so it was ignored.", label,
            timeout));
    };
    if code < 0 {
        return note(format!("{} could not be started, so it was ignored.", label));
    }
    let cut = if err.1 { CUT.replace("{}", &max_bytes.to_string()) } else { String::new() };
    let said = format!("{}{}", err.0, cut).trim_matches(SPACE).to_string();
    let no_reason = NO_REASON.replace("{}", event);
    if code == BLOCK_CODE {
        return (if said.is_empty() { no_reason } else { said }, String::new(), String::new());
    }
    if code != 0 {
        let extra = if said.is_empty() { String::new() } else { format!(" It said: {}", said) };
        return note(format!("{} failed with exit code {}, so it was ignored.{}", label, code, extra));
    }
    if out.1 {
        return note(format!("{} printed more than {} bytes, so its output was ignored.", label, max_bytes));
    }
    if out.0.trim_matches(SPACE).is_empty() {
        return note(String::new());
    }
    let reply: Value = serde_json::from_str(&out.0).unwrap_or(Value::Null);
    if !reply.is_object() {
        return note(format!("{} printed something that is not a JSON object, so its output was ignored.", label));
    }
    let field = |key: &str| reply[key].as_str().unwrap_or("").trim_matches(SPACE).to_string();
    let (context, reason) = (field("additionalContext"), field("reason"));
    match &reply["decision"] {
        Value::Null => (String::new(), context, String::new()),
        Value::String(d) if d == "block" || d == "deny" => {
            (if reason.is_empty() { no_reason } else { reason }, context, String::new())
        }
        _ => (String::new(), context,
            format!("{} gave a decision other than \"block\" or \"deny\", so the decision was ignored.", label)),
    }
}

fn run_command(command: &str, data: &[u8], cwd: &str, timeout: u64, max_bytes: usize) -> (Option<i32>, Output, Output) {
    // (exit code, stdout, stderr) of one hook. The code is None after a timeout and -1 if it could not start.
    let failed = (Some(-1), (String::new(), false), (String::new(), false));
    let Ok(mut child) = Command::new("/bin/sh").args(["-c", command]).current_dir(cwd).stdin(Stdio::piped())
        .stdout(Stdio::piped()).stderr(Stdio::piped()).process_group(0).spawn() else {
        return failed; // also a command with a NUL byte in it
    };
    let (Some(mut stdin), Some(stdout), Some(stderr)) = (child.stdin.take(), child.stdout.take(), child.stderr.take())
    else {
        return failed;
    };
    let input = data.to_vec();
    // An error here means the hook ended without reading all of its input, which is allowed.
    std::thread::spawn(move || stdin.write_all(&input));
    let (out_done, out_rx) = mpsc::channel();
    let (err_done, err_rx) = mpsc::channel();
    std::thread::spawn(move || out_done.send(drain(stdout, max_bytes)));
    std::thread::spawn(move || err_done.send(drain(stderr, max_bytes)));

    let deadline = Instant::now() + Duration::from_secs(timeout);
    let mut status = None;
    while status.is_none() && Instant::now() < deadline {
        status = child.try_wait().unwrap_or(None);
        if status.is_none() {
            std::thread::sleep(POLL);
        }
    }
    let timed_out = status.is_none();
    stop_group(child.id()); // the hook after a timeout, or whatever it left running in the background
    let code = match child.wait() {
        Ok(status) => status.code().unwrap_or_else(|| 128 + status.signal().unwrap_or(0)),
        Err(_) => -1,
    };
    // A process that left the group may hold a pipe open, so wait for each only a moment.
    let out = out_rx.recv_timeout(GRACE).unwrap_or_default();
    let err = err_rx.recv_timeout(GRACE).unwrap_or_default();
    (if timed_out { None } else { Some(code) }, out, err)
}

fn drain(mut pipe: impl Read, max_bytes: usize) -> Output {
    // Keep the first max_bytes bytes. Read the rest too, so a hook that prints a lot is never stuck writing.
    let (mut kept, mut total, mut size) = (Vec::new(), 0, 1);
    let mut buffer = vec![0u8; CHUNK];
    while size > 0 {
        // ends at end of file, which comes at the latest when the group is stopped
        size = match pipe.read(&mut buffer) {
            Ok(n) => n,
            Err(e) if e.kind() == ErrorKind::Interrupted => continue, // a signal arrived: read again
            Err(_) => 0, // a broken pipe reads as the end
        };
        let room = max_bytes.saturating_sub(kept.len()).min(size);
        kept.extend_from_slice(&buffer[..room]);
        total += size;
    }
    (String::from_utf8_lossy(&kept).into_owned(), total > max_bytes)
}

fn stop_group(pid: u32) -> bool {
    // True if any process was still in the group. The system's kill, since std can only signal one process.
    let target = format!("-{}", pid); // a negative id names the group (process_group(0) made it the shell's pid)
    let status = Command::new("kill").args(["-KILL", "--", &target]).stdout(Stdio::null()).stderr(Stdio::null())
        .status();
    status.map(|s| s.success()).unwrap_or(false)
}

fn as_json(text: &str) -> String {
    Value::from(text).to_string()
}

fn verdict(decision: &str, reason: &str, contexts: &[String], notes: &[String], ran: usize) -> Value {
    json!({"decision": decision, "reason": reason, "context": contexts.join("\n"), "notes": notes, "ran": ran})
}
