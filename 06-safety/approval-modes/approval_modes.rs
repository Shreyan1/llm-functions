// approval_modes - combine the session's approval mode with a rule verdict: run, ask the user, or refuse.
//
//   let verdict = check_permission(name, arguments, &rules, "ask", None, root)?;   // 06-safety/permission-rules
//   let outcome = apply_mode("accept_edits", name, arguments, &verdict, None, None, root)?;
//   // outcome["decision"] is "run", "ask" or "refuse", and outcome["reason"] is one sentence
//
// kinds, hard_deny: None for the defaults. Returns {"decision", "by", "reason"}.
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};
use std::collections::HashSet;

const MODES: [&str; 4] = ["default", "accept_edits", "read_only", "full_auto"];
// Refused in every mode, even when a rule allows them. A command matches an entry when its first word is the
// entry's first word and every other word of the entry appears in it, in any order.
const HARD_DENY: [&str; 12] = ["rm -rf /", "rm -fr /", "rm -rf ~", "rm -fr ~", "rm -rf $HOME", "sudo", "su",
    "shutdown", "reboot", "git push --force", "git push -f", "git reset --hard"];
const SPACE: &[char] = &[' ', '\t', '\r', '\n'];
const BAD_JSON: &str = concat!("The arguments are not a valid JSON object, so the call cannot be checked; ",
    "send them again as a JSON object.");
const READ_ONLY: &str = concat!("The session is in read_only mode, which runs only tools that read, ",
    "so describe what you would do instead.");
const RUN_FULL_AUTO: &str = "The rules do not settle this call, so full_auto mode runs it without asking.";
const RUN_READ: &str = "The rules do not settle this call, and reading inside the project runs without asking.";
const RUN_EDIT: &str = concat!("The rules do not settle this call, ",
    "so accept_edits mode runs this edit inside the project without asking.");
const ASK_READ: &str = concat!("The path is outside the project and no rule covers it, ",
    "so reading it needs the user's approval.");
const ASK_EDIT: &str = concat!("The file is outside the project, and accept_edits mode runs edits only inside it, ",
    "so this needs the user's approval.");
const ASK_ACCEPT_EDITS: &str = concat!("The rules do not settle this call, ",
    "and accept_edits mode runs only edits inside the project without asking, so this needs the user's approval.");
const ASK_DEFAULT: &str = "The rules do not settle this call, so default mode asks the user before it runs.";
const HARD: &str = "which no rule or mode can allow.";
const VERDICT: &str = concat!("the verdict must be a check_permission result, ",
    "with a decision of \"allow\", \"ask\" or \"deny\"");

pub fn apply_mode(mode: &str, tool_name: &str, arguments: &str, verdict: &Value, kinds: Option<&Value>,
    hard_deny: Option<&Value>, root: &str) -> Result<Value, String> {
    // tool name -> [kind, the argument that holds the command or path]. Tools not in the table are kind "other".
    let defaults = json!({"shell": ["shell", "command"], "bash": ["shell", "command"], "read_file": ["read", "path"],
        "list_files": ["read", "path"], "write_file": ["edit", "path"], "edit_file": ["edit", "path"]});
    let kinds = kinds.unwrap_or(&defaults);
    let hard_deny = hard_deny.cloned().unwrap_or_else(|| json!(HARD_DENY));
    // 1. Check the inputs, so a typo in a mode name never quietly means another mode.
    if !MODES.contains(&mode) {
        return Err(fail(&format!("unknown mode \"{}\"; use default, accept_edits, read_only or full_auto", mode)));
    }
    let decision = verdict["decision"].as_str().filter(|d| ["allow", "ask", "deny"].contains(d));
    let (Some(decision), Some(rule), Some(verdict_reason)) =
        (decision, verdict["rule"].as_str(), verdict["reason"].as_str()) else {
        return Err(fail(VERDICT));
    };
    let entries = read_hard_deny(&hard_deny)?;
    let pair = kinds.get(tool_name).cloned().unwrap_or_else(|| json!(["other", ""]));
    let kind = pair[0].as_str().unwrap_or("");
    let known = pair.as_array().map_or(0, Vec::len) == 2 && ["read", "edit", "shell", "other"].contains(&kind);
    let Some(name) = pair[1].as_str().filter(|_| known) else {
        let problem = "must be [kind, argument], with kind read, edit, shell or other";
        return Err(fail(&format!("the kind of \"{}\" {}", tool_name, problem)));
    };

    // 2. A deny from the rules is final, because no mode loosens a deny. Then read the arguments.
    if decision == "deny" {
        return Ok(outcome("refuse", "rules", verdict_reason));
    }
    // some local models send "" for a tool without arguments
    let text = if arguments.trim_matches(SPACE).is_empty() { "{}" } else { arguments };
    let Ok(Value::Object(args)) = serde_json::from_str::<Value>(text) else {
        return Ok(outcome("refuse", "rules", BAD_JSON));
    };
    let value = args.get(name).and_then(Value::as_str);

    // 3. The hard-deny list applies in every mode and beats any allow rule.
    if let (Some(command_line), "shell") = (value, kind) {
        for command in split_command(command_line) {
            let present: HashSet<&String> = command[1..].iter().collect();
            for (entry, words) in &entries {
                if command[0] == words[0] && words[1..].iter().all(|word| present.contains(word)) {
                    let reason = format!("The command matches the hard-deny entry \"{}\", {}", entry, HARD);
                    return Ok(outcome("refuse", "hard_deny", &reason));
                }
            }
        }
    }

    // 4. Read-only mode refuses everything that is not a read, whatever the rules allow.
    if mode == "read_only" && kind != "read" {
        return Ok(outcome("refuse", "mode", READ_ONLY));
    }

    // 5. A rule that decided, or an allow, stands. The mode only settles what the rules left open.
    if !rule.is_empty() || decision == "allow" {
        return Ok(outcome(if decision == "allow" { "run" } else { "ask" }, "rules", verdict_reason));
    }

    // 6. The mode decides. Full auto runs it, reads inside the project run, accept_edits runs edits inside it.
    let inside = value.is_some_and(|path| is_inside(path, root));
    let (decision, reason) = if mode == "full_auto" {
        ("run", RUN_FULL_AUTO)
    } else if kind == "read" {
        if inside { ("run", RUN_READ) } else { ("ask", ASK_READ) }
    } else if mode == "accept_edits" && kind == "edit" {
        if inside { ("run", RUN_EDIT) } else { ("ask", ASK_EDIT) }
    } else {
        ("ask", if mode == "accept_edits" { ASK_ACCEPT_EDITS } else { ASK_DEFAULT })
    };
    Ok(outcome(decision, "mode", reason))
}

// Each entry with its words, [(entry, words)]. An entry must be exactly one command.
fn read_hard_deny(hard_deny: &Value) -> Result<Vec<(&str, Vec<String>)>, String> {
    let list = hard_deny.as_array().ok_or_else(|| fail("hard_deny must be a list of commands"))?;
    let mut entries = Vec::new();
    for entry in list {
        let mut commands = entry.as_str().map(split_command).unwrap_or_default();
        if commands.len() != 1 {
            let shown = serde_json::to_string(entry).map_err(|e| e.to_string())?;
            return Err(fail(&format!("every hard_deny entry must be one command, such as \"sudo\", not {}", shown)));
        }
        entries.push((entry.as_str().unwrap_or(""), commands.remove(0)));
    }
    Ok(entries)
}

fn outcome(decision: &str, by: &str, reason: &str) -> Value {
    json!({"decision": decision, "by": by, "reason": reason})
}

fn fail(message: &str) -> String {
    format!("apply_mode: {}", message)
}

// Commands as lists of words, cut at ; & | ( ) ` and newlines, with quotes and backslashes dropped
// (so r'm' reads as rm). Leading NAME=value words are dropped, and "~/" or "/*" read as "~" or "/".
fn split_command(command: &str) -> Vec<Vec<String>> {
    let mut commands: Vec<Vec<String>> = Vec::new();
    let mut words: Vec<String> = Vec::new();
    let mut word = String::new();
    for c in command.chars().chain(std::iter::once('\n')) {
        if "'\"\\".contains(c) {
            continue;
        }
        if " \t\r;&|()`\n".contains(c) && !word.is_empty() {
            if word.ends_with("/*") {
                word.pop();
            }
            if word.chars().count() > 1 && word.ends_with('/') {
                word.pop();
            }
            words.push(std::mem::take(&mut word));
        }
        if ";&|()`\n".contains(c) {
            // FOO=1 sudo x still runs sudo
            let n = words.iter().take_while(|w| is_assignment(w)).count();
            if words.len() > n {
                commands.push(words.split_off(n));
            }
            words.clear();
        } else if !" \t\r".contains(c) {
            word.push(c);
        }
    }
    commands
}

// A NAME=value word: a letter or _, then letters, digits or _, then "=".
fn is_assignment(word: &str) -> bool {
    let Some((name, _)) = word.split_once('=') else { return false };
    !name.is_empty()
        && name.chars().enumerate().all(|(k, c)| c == '_' || c.is_ascii_alphabetic() || (k > 0 && c.is_ascii_digit()))
}

// The path's segments after resolving . and .. by text alone. At the top of an absolute path, /.. is /.
fn segments(path: &str) -> Vec<&str> {
    let absolute = path.starts_with('/');
    let mut stack: Vec<&str> = Vec::new();
    for segment in path.split('/') {
        if segment == ".." && stack.last().is_some_and(|s| *s != "..") {
            stack.pop();
        } else if !segment.is_empty() && segment != "." && (segment != ".." || !absolute) {
            stack.push(segment);
        }
    }
    stack
}

// A relative path that does not climb out, or an absolute path under an absolute root.
fn is_inside(path: &str, root: &str) -> bool {
    if path.trim_matches(SPACE).is_empty() {
        return false;
    }
    let stack = segments(path);
    if !path.starts_with('/') {
        return stack.first() != Some(&"..");
    }
    let top = segments(root);
    root.starts_with('/') && !top.is_empty() && stack.starts_with(&top)
}
