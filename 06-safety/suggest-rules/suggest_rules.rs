// suggest_rules - read past sessions and suggest allow rules for tool calls the user approved again and again.
//
//   let sessions = json!([{"path": "s1.jsonl", "approved": ["call_1", "call_4"]}]);
//   let check = |name: &str, args: &str| check_permission(name, args, &rules, "ask", None, root); // permission-rules
//   let found = suggest_rules(&sessions, &check, root, 3, 2, 50, 2_000_000)?; // {"suggestions", "withheld", "notes"}
//
// Session files are JSON Lines as written by 04-sessions/session-resume. Nothing is written; the user picks.
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};
use std::collections::{HashMap, HashSet};
use std::io::Read;

// The existing rules: (tool name, arguments) -> a verdict such as {"decision": "allow" | "ask" | "deny"}.
pub type Check<'a> = &'a dyn Fn(&str, &str) -> Result<Value, String>;

// tool name -> (the argument a rule's pattern names, its kind), as in permission-rules
const FIELDS: [(&str, &str, &str); 6] = [("shell", "command", "shell"), ("bash", "command", "shell"),
    ("read_file", "path", "path"), ("write_file", "path", "path"), ("edit_file", "path", "path"),
    ("list_files", "path", "path")];
// Never suggested: commands that delete, change permissions, run other code, reach the network or rewrite history.
const NEVER: [&str; 52] = ["rm", "rmdir", "shred", "dd", "mkfs", "truncate", "chmod", "chown", "chgrp", "sudo", "su",
    "doas", "kill", "killall", "pkill", "shutdown", "reboot", "sh", "bash", "zsh", "fish", "eval", "exec", "source",
    "env", "xargs", "nohup", "timeout", "nice", "command", "find", "npx", "python", "python3", "node",
    "ruby", "perl", "php", "curl", "wget", "ssh", "scp", "rsync", "nc", "git push", "git reset",
    "git clean", "git checkout", "git restore", "git rebase", "npm publish", "cargo publish"];
const OPERATORS: &str = ";&|<>$`(){}\\\n\r";
// Path segments that look like secrets, keys or git internals: exact names, then endings, then words inside.
const SENSITIVE: [&str; 9] = [".git", ".ssh", ".aws", ".gnupg", ".netrc", ".npmrc", ".pypirc", "id_rsa", "id_ed25519"];
const SENSITIVE_ENDS: [&str; 4] = [".pem", ".key", ".p12", ".pfx"];
const SENSITIVE_WORDS: [&str; 3] = ["secret", "credential", "password"];
const PLAIN: &str = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._+-";
const SUBCOMMAND: &str = "abcdefghijklmnopqrstuvwxyz0123456789-_:";
const BARE: &str =
    "This tool has no argument a rule can name, so the only rule would be its bare name, which allows every call.";
const CHAINED: &str =
    "The command chains, pipes, redirects or uses variables, so a prefix rule cannot describe it safely.";
const UNUSUAL: &str =
    "It starts with a path, an assignment or unusual characters, so no safe pattern can be made from it.";
const OUTSIDE: &str = "The path is outside the project, and rules are only suggested for paths inside it.";
const SECRET_END: &str = "which looks like a secret, a key or git internals.";
const SHAPE: &str = "sessions must be a list of {\"path\": text, \"approved\": [call ids as text]}";

struct Group { subject: String, count: usize, sessions: usize, last: usize, example: String, reason: String }

pub fn suggest_rules(sessions: &Value, check: Check, root: &str, min_count: usize, min_sessions: usize,
    max_sessions: usize, max_bytes: usize) -> Result<Value, String> {
    // 1. Check the arguments.
    if min_count.min(min_sessions).min(max_sessions).min(max_bytes) < 1 {
        return Err(fail("min_count, min_sessions, max_sessions and max_bytes must all be at least 1"));
    }
    let sessions = sessions.as_array().ok_or_else(|| fail(SHAPE))?;
    let mut groups: Vec<Group> = Vec::new();
    let mut index: HashMap<String, usize> = HashMap::new();
    let mut notes: Vec<String> = Vec::new();
    if sessions.len() > max_sessions {
        notes.push(format!("Read only the first {} of {} sessions.", max_sessions, sessions.len()));
    }
    for (s, entry) in sessions.iter().take(max_sessions).enumerate() {
        let approved = entry["approved"].as_array().filter(|a| a.iter().all(|i| i.is_string()));
        let (Some(path), Some(approved)) = (entry["path"].as_str(), approved) else { return Err(fail(SHAPE)) };
        let calls = read_calls(path, max_bytes, &mut notes)?;
        // 4. Each approved call, once: generalise it, skip it if a rule already allows it, count it in its group.
        let mut seen: HashSet<&str> = HashSet::new();
        for call_id in approved.iter().filter_map(|i| i.as_str()) {
            let Some(function) = calls.get(call_id).filter(|_| seen.insert(call_id)) else { continue };
            let (Some(name), Some(arguments)) = (function["name"].as_str(), function["arguments"].as_str()) else {
                continue;
            };
            let Some((subject, example, mut reason)) = generalise(name, arguments, root) else { continue };
            let decision = check(name, arguments)?;
            if decision["decision"] == "allow" {
                continue; // already covered: this call would not ask again
            }
            if decision["decision"] == "deny" {
                reason = format!("Your current rules deny \"{}\", so a rule for this group is not suggested.", example);
            }
            let at = *index.entry(subject.clone()).or_insert(groups.len());
            if at == groups.len() {
                groups.push(Group { subject, count: 0, sessions: 0, last: usize::MAX, example, reason: String::new() });
            }
            let group = &mut groups[at];
            group.count += 1;
            group.sessions += usize::from(group.last != s);
            group.last = s;
            if group.reason.is_empty() {
                group.reason = reason; // one risky call withholds the whole group
            }
        }
    }

    // 5. Keep groups above both thresholds, most approvals first; split into suggestions and withheld.
    groups.retain(|g| g.count >= min_count && g.sessions >= min_sessions);
    groups.sort_by(|a, b| b.count.cmp(&a.count).then(b.sessions.cmp(&a.sessions)));
    let mut suggestions: Vec<Value> = Vec::new();
    let mut withheld: Vec<Value> = Vec::new();
    for g in groups {
        if g.reason.is_empty() {
            suggestions.push(json!({"rule": g.subject, "count": g.count, "sessions": g.sessions,
                "example": g.example}));
        } else {
            withheld.push(json!({"subject": g.subject, "count": g.count, "sessions": g.sessions,
                "example": g.example, "reason": g.reason}));
        }
    }
    Ok(json!({"suggestions": suggestions, "withheld": withheld, "notes": notes}))
}

fn fail(message: &str) -> String {
    format!("suggest_rules: {}", message)
}

fn read_calls(path: &str, max_bytes: usize, notes: &mut Vec<String>) -> Result<HashMap<String, Value>, String> {
    // 2. Read the start of the file, up to max_bytes; a cut last line is dropped.
    let mut data: Vec<u8> = Vec::new();
    let limit = u64::try_from(max_bytes).unwrap_or(u64::MAX).saturating_add(1);
    std::fs::File::open(path).and_then(|f| f.take(limit).read_to_end(&mut data))
        .map_err(|_| fail(&format!("cannot read the session file {}", path)))?;
    if data.len() > max_bytes {
        let cut = data[..max_bytes].iter().rposition(|&b| b == b'\n').map_or(0, |i| i + 1);
        data.truncate(cut);
        notes.push(format!("Read only the start of {}, because it is larger than {} bytes.", path, max_bytes));
    }
    // 3. Every tool call the session made, by id. Lines that are not message records are skipped.
    let mut calls: HashMap<String, Value> = HashMap::new();
    for line in String::from_utf8_lossy(&data).split('\n') {
        let Ok(record) = serde_json::from_str::<Value>(line) else { continue };
        let message = &record["message"];
        if record["type"] != "message" || !message.is_object() || message["role"] != "assistant" {
            continue;
        }
        for call in message["tool_calls"].as_array().into_iter().flatten() {
            if let (Some(id), true) = (call["id"].as_str(), call.is_object()) {
                calls.entry(id.to_string()).or_insert_with(|| call["function"].clone());
            }
        }
    }
    Ok(calls)
}

fn clip(text: &str) -> String {
    if text.chars().count() > 120 { text.chars().take(120).collect::<String>() + "..." } else { text.to_string() }
}

fn generalise(name: &str, arguments: &str, root: &str) -> Option<(String, String, String)> {
    // One call -> (subject, example, reason); reason "" means the subject is a rule worth suggesting.
    let blank = |t: &str| t.trim_matches(|c| matches!(c, ' ' | '\t' | '\r' | '\n')).is_empty();
    let args: Value = if blank(arguments) { json!({}) } else { serde_json::from_str(arguments).ok()? };
    let Some(&(_, field, kind)) = FIELDS.iter().find(|f| f.0 == name) else {
        return args.is_object().then(|| (name.to_string(), clip(arguments), BARE.to_string()));
    };
    let value = args.get(field).and_then(|v| v.as_str()).filter(|v| !blank(v))?;
    let example = clip(value);
    if kind == "shell" {
        let spaced = value.replace('\t', " ");
        let words: Vec<&str> = spaced.split(' ').filter(|w| !w.is_empty()).collect();
        let first = words.first().copied().unwrap_or("");
        let eq = if first.contains('=') { "=" } else { "" };
        let head = format!("{}({}{} ...)", name, first.split('=').next().unwrap_or(""), eq); // never a value
        if value.chars().any(|c| OPERATORS.contains(c)) {
            return Some((head, example, CHAINED.to_string()));
        }
        let program = first.strip_prefix("./").unwrap_or(first);
        let odd = program.starts_with(['.', '_', '+', '-']) || program.chars().any(|c| !PLAIN.contains(c));
        if program.is_empty() || odd {
            return Some((head, example, UNUSUAL.to_string()));
        }
        // The program, its subcommand if it has one, and the script name after `run`.
        let mut take = 1;
        if words.len() > 1 && is_subcommand(words[1]) {
            take = if words[1] == "run" && words.len() > 2 && is_subcommand(words[2]) { 3 } else { 2 };
        }
        let prefix = &words[..take];
        return Some((format!("{}({}*)", name, prefix.join(" ")), example, risky(prefix)));
    }
    let path = normalise_path(value, root);
    if path == ".." || path.starts_with('/') || path.starts_with("../") {
        return Some((format!("{}(outside the project)", name), example, OUTSIDE.to_string()));
    }
    let segments: Vec<&str> = path.split('/').collect();
    if segments[0].chars().any(|c| !PLAIN.contains(c)) {
        return Some((format!("{}({} ...)", name, segments[0]), example, UNUSUAL.to_string()));
    }
    let pattern = if segments.len() > 1 { format!("{}/**", segments[0]) } else { path.clone() };
    let rule = format!("{}({})", name, pattern);
    for seg in &segments {
        let low = seg.to_lowercase();
        if SENSITIVE.contains(&low.as_str()) || low.starts_with(".env")
            || SENSITIVE_ENDS.iter().any(|e| low.ends_with(e)) || SENSITIVE_WORDS.iter().any(|w| low.contains(w)) {
            let reason = format!("A rule for this would also allow \"{}\", {}", clip(&path), SECRET_END);
            return Some((rule, example, reason));
        }
    }
    Some((rule, example, String::new()))
}

fn is_subcommand(word: &str) -> bool {
    word.chars().count() <= 24 && word.starts_with(|c: char| c.is_ascii_lowercase())
        && word.chars().all(|c| SUBCOMMAND.contains(c))
}

fn risky(prefix: &[&str]) -> String {
    // The rule "prefix*" is risky if it would match a NEVER command, or if any of its words starts one.
    let text = prefix.join(" ");
    let tails: Vec<String> = (0..prefix.len()).map(|i| prefix[i..].join(" ")).collect();
    for never in NEVER {
        if never.starts_with(&text) || tails.iter().any(|t| t == never || t.starts_with(&format!("{} ", never))) {
            return format!("A rule for this would also allow \"{}\", which is on the never-suggest list of commands \
                that delete, change permissions, run other code, reach the network or rewrite history.", never);
        }
    }
    String::new()
}

fn clean_path(path: &str) -> String {
    // Resolve . and .. by text alone, as permission-rules does.
    let absolute = path.starts_with('/');
    let mut stack: Vec<&str> = Vec::new();
    for segment in path.split('/') {
        if segment == ".." && stack.last().is_some_and(|s| *s != "..") {
            stack.pop();
        } else if !segment.is_empty() && segment != "." && (segment != ".." || !absolute) {
            stack.push(segment);
        }
    }
    let result = format!("{}{}", if absolute { "/" } else { "" }, stack.join("/"));
    if result.is_empty() { ".".to_string() } else { result }
}

fn normalise_path(path: &str, root: &str) -> String {
    // Clean the path, then make a path inside `root` relative to it.
    let result = clean_path(path);
    if !root.is_empty() && result.starts_with('/') {
        let prefix = format!("{}/", clean_path(root).trim_end_matches('/'));
        if format!("{}/", result).starts_with(&prefix) {
            let rest = &result[prefix.len().min(result.len())..];
            return if rest.is_empty() { ".".to_string() } else { rest.to_string() };
        }
    }
    result
}
