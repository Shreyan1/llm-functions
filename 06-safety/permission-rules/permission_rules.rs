// permission_rules - decide whether a tool call is allowed, needs the user's approval, or is denied.
//
//   let rules = json!({"allow": ["read_file", "shell(git status*)"], "ask": [], "deny": ["edit_file(.env)"]});
//   let verdict = check_permission(name, arguments, &rules, "ask", None, "/home/me/project")?;
//
// fields: None for the default table. Returns {"decision", "rule", "reason"}; Err on a malformed rule.
// Matching shell text is a convenience, not a security boundary. Run tools in a sandbox.
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};

// Strictness. 1 is kept for "allowed only by the default", which outranks "allowed by a rule".
const RANK: [(&str, i32); 3] = [("allow", 0), ("ask", 2), ("deny", 3)];
const SPACE: &[char] = &[' ', '\t', '\r', '\n'];
// What the rules cannot see into, by level: 1 redirection, 2 assignment, 3 substitution, 4 unclosed;
// 5 is for paths: outside the root, where only a rule that names the path may allow it.
const HIDDEN: [&str; 6] = ["",
    concat!("The command redirects input or output with < or >, which these rules cannot check, ",
        "so it needs the user's approval."),
    concat!("The command sets environment variables before it runs, which these rules cannot check, ",
        "so it needs the user's approval."),
    concat!("The command contains $(...), backticks or <(...), which these rules cannot check, ",
        "so it needs the user's approval."),
    concat!("The command has an unclosed quote or an unbalanced bracket, ",
        "so it cannot be checked and needs the user's approval."),
    "The path is outside the project and no rule names it, so it needs the user's approval."];
const BAD_JSON: &str = concat!("The arguments are not a valid JSON object, so the call cannot be checked; ",
    "send them again as a JSON object.");

struct Rule { decision: &'static str, text: String, tool: String, pattern: Option<String>, anywhere: bool }

pub fn check_permission(tool_name: &str, arguments: &str, rules: &Value, default: &str,
    fields: Option<&Value>, root: &str) -> Result<Value, String> {
    // tool name -> [the argument a rule's pattern is matched against, how it is matched]
    let defaults = json!({"shell": ["command", "shell"], "bash": ["command", "shell"],
        "read_file": ["path", "path"], "write_file": ["path", "path"],
        "edit_file": ["path", "path"], "list_files": ["path", "path"]});
    let fields = fields.unwrap_or(&defaults);
    if rank(default) < 0 {
        return Err(fail(&format!("the default must be \"allow\", \"ask\" or \"deny\", not \"{}\"", default)));
    }

    // 1. Parse every rule, so a broken rule is reported even when this call does not need it.
    let lists = rules.as_object().ok_or_else(|| fail("rules must be an object with allow, ask and deny lists"))?;
    if let Some(key) = lists.keys().find(|key| rank(key) < 0) {
        return Err(fail(&format!("unknown rule list \"{}\"; use allow, ask and deny", key)));
    }
    let mut parsed: Vec<Rule> = Vec::new();
    for (decision, _) in RANK {
        let list = lists.get(decision).cloned().unwrap_or(json!([]));
        let list = list.as_array().ok_or_else(|| fail(&format!("the \"{}\" rules must be a list", decision)))?;
        for rule in list { parsed.push(parse_rule(decision, rule, fields, root)?); }
    }

    // 2. Read the arguments. Some local models send "" for a tool without arguments.
    let text = if arguments.trim_matches(SPACE).is_empty() { "{}" } else { arguments };
    let Ok(Value::Object(args)) = serde_json::from_str::<Value>(text) else {
        return Ok(json!({"decision": "deny", "rule": "", "reason": BAD_JSON}));
    };

    // 3. Turn the designated argument into the subjects: the separate commands, or one path.
    let (name, kind) = field_of(fields, tool_name);
    let value = args.get(name).and_then(|v| v.as_str());
    let (mut subjects, mut hidden) = (vec![String::new()], 0); // a tool with no designated argument has one subject
    match value {
        Some(value) if kind == "shell" => (subjects, hidden) = split_command(value),
        _ if fields.get(tool_name).is_none() => {}
        Some(value) if !value.trim_matches(SPACE).is_empty() => subjects = vec![normalise_path(value, root)],
        _ => subjects = Vec::new(),
    }
    if subjects.is_empty() {
        let reason = format!("The call has no usable \"{}\" argument, so it cannot be checked.", name);
        return Ok(json!({"decision": "deny", "rule": "", "reason": reason}));
    }

    // 4. Each subject takes its strictest matching rule, else the default. The strictest subject decides.
    let mut worst = (-1, default, "", "");
    let mut used: Vec<&str> = Vec::new();
    for subject in &subjects {
        let (mut decision, mut rule, mut best, mut named) = (default, "", -1, false);
        for r in &parsed {
            if r.tool == tool_name
                && r.pattern.as_ref().map_or(true, |p| matches(p, subject, kind == "path", r.anywhere)) {
                named |= r.pattern.is_some();
                if rank(r.decision) > best { (decision, rule, best) = (r.decision, r.text.as_str(), rank(r.decision)); }
            }
        }
        // a bare rule or the default never allows a path outside the root
        if kind == "path" && outside(subject) && !named { hidden = 5; }
        let level = if decision == "allow" && rule.is_empty() { 1 } else { rank(decision) };
        if level > worst.0 { worst = (level, decision, rule, subject.as_str()); }
        if !used.contains(&rule) { used.push(rule); } // name each rule once
    }

    // 5. Never allow a hidden command or an outside path no rule names. Else say which rule or default decided.
    Ok(explain(worst, &used, kind, hidden))
}

// The verdict for the strictest subject, (rank, decision, rule, subject), with its reason in words.
fn explain(worst: (i32, &str, &str, &str), used: &[&str], kind: &str, hidden: usize) -> Value {
    let (level, mut decision, rule, subject) = worst;
    let mut rule = rule.to_string();
    let command = if kind == "shell" { format!("the command \"{}\"", subject) } else { String::new() };
    let shown = if command.is_empty() { String::new() } else { format!(" for {}", command) };
    let reason = if level <= 1 && hidden > 0 {
        (decision, rule) = ("ask", String::new());
        HIDDEN[hidden].to_string()
    } else if level == 0 {
        let named: Vec<String> = used.iter().map(|u| format!("the rule \"{}\"", u)).collect();
        rule = used.join(", ");
        format!("Allowed by {}.", named.join(" and "))
    } else if rule.is_empty() {
        let place = if command.is_empty() { "this call" } else { &command };
        format!("No rule matches {}, so the default \"{}\" applies.", place, decision)
    } else if decision == "deny" {
        format!("Denied by the rule \"{}\"{}.", rule, shown)
    } else {
        format!("The rule \"{}\" requires the user's approval{}.", rule, shown)
    };
    json!({"decision": decision, "rule": rule, "reason": reason})
}

fn rank(decision: &str) -> i32 {
    RANK.iter().find(|(d, _)| *d == decision).map_or(-1, |(_, r)| *r)
}

fn fail(message: &str) -> String {
    format!("check_permission: {}", message)
}

// The designated argument and kind of a tool, or ("", "") if the fields table does not name it.
fn field_of<'a>(fields: &'a Value, tool: &str) -> (&'a str, &'a str) {
    let entry = &fields[tool];
    (entry[0].as_str().unwrap_or(""), entry[1].as_str().unwrap_or(""))
}

// `tool` or `tool(pattern)` -> Rule; anything else is an error.
fn parse_rule(decision: &'static str, rule: &Value, fields: &Value, root: &str) -> Result<Rule, String> {
    let rule = rule.as_str().ok_or_else(|| fail("every rule must be a string"))?;
    let bad = |problem: &str| fail(&format!("the rule \"{}\" {}", rule, problem));
    let (tool, rest) = rule.split_once('(').unwrap_or((rule, ""));
    let make = |pattern, anywhere| Rule { decision, text: rule.to_string(), tool: tool.to_string(), pattern, anywhere };
    if tool.is_empty() || !tool.chars().all(|c| c.is_ascii_alphanumeric() || "_.-".contains(c)) {
        let unbalanced = !rule.contains('(') && rule.contains(')');
        return Err(bad(if unbalanced { "has unbalanced parentheses" } else { "has an invalid tool name" }));
    }
    if !rule.contains('(') { return Ok(make(None, false)); }
    let pattern = rest.strip_suffix(')').unwrap_or(rest);
    if !rule.ends_with(')') || pattern.matches('(').count() != pattern.matches(')').count() {
        return Err(bad("has unbalanced parentheses"));
    }
    if pattern.trim_matches(SPACE).is_empty() { return Err(bad("has an empty pattern")); }
    if pattern.trim_matches(SPACE) != pattern { return Err(bad("has a pattern that starts or ends with a space")); }
    if fields.get(tool).is_none() {
        return Err(bad(&format!("has a pattern, but \"{}\" has no designated argument", tool)));
    }
    let kind = field_of(fields, tool).1;
    // A path pattern without "/" matches the file name at any depth, as in .gitignore.
    if kind == "path" { return Ok(make(Some(normalise_path(pattern, root)), !pattern.contains('/'))); }
    if kind != "shell" { return Err(fail(&format!("the tool \"{}\" has an unknown kind \"{}\"", tool, kind))); }
    let (parts, hidden) = split_command(pattern);
    if parts.len() != 1 || hidden >= 3 { // a pattern the splitter cuts in two could never match one command
        return Err(bad("must describe one command, without ; & | $( or backticks"));
    }
    // Commands are matched without their leading assignments, so a pattern must be too.
    if hidden == 2 { return Err(bad("must not start with a NAME=value assignment")); }
    Ok(make(parts.into_iter().next(), false)) // matched in the same form as commands: no quotes, single spaces
}

// Cut a command line into commands, each with its words joined by one space and its quotes and
// escaping backslashes removed, so r'm' and \rm read as rm. Returns (commands, hidden level as in HIDDEN).
fn split_command(command: &str) -> (Vec<String>, usize) {
    let chars: Vec<char> = command.chars().collect();
    let mut commands = vec![vec![String::new()]]; // the last word of the last command is the word being read
    let mut stack: Vec<char> = Vec::new(); // what closes each open quote, $( ( <( or backtick: ' " ) or `
    let mut hidden = 0;
    let mut i = 0;
    while i < chars.len() {
        let (c, top) = (chars[i], stack.last().copied()); // top: what closes the innermost open part
        let after = chars.get(i + 1).copied().unwrap_or(' ');
        let Some(words) = commands.last_mut() else { break }; // never: commands and their words start non-empty
        let Some(word) = words.last_mut() else { break }; // and only grow
        if top == Some(c) {
            stack.pop(); // the end of a quote, $( ( <( or a backtick
            if c == ')' || c == '`' { commands.push(vec![String::new()]); }
        } else if top == Some('\'') {
            word.push(c);
        } else if c == '\\' {
            word.extend(chars.get(i + 1)); // an escaped character is never an operator
            i += 1;
        } else if c == '`' || ("$<>".contains(c) && after == '(') {
            // $( ) and backticks run a command even inside double quotes; <( ) and >( ) run one too.
            hidden = hidden.max(3);
            stack.push(if c == '`' { c } else { ')' });
            commands.push(vec![String::new()]);
            i += if c == '`' { 0 } else { 1 };
        } else if top == Some('"') {
            word.push(c);
        } else if c == '\'' || c == '"' {
            stack.push(c); // the start of a quote
        } else if c == '<' || c == '>' || (c == '&' && after == '>') {
            // > file, >> file, < file and &> file are redirections; 2>&1 only copies a descriptor.
            let copy = c != '&' && after == '&' && chars.get(i + 2).is_some_and(|d| d.is_ascii_digit());
            hidden = hidden.max(if copy { 0 } else { 1 });
            word.push(c);
            if after == '&' || after == '>' { // so the & of 2>&1 or the > of &> is not read again
                word.push(after);
                i += 1;
            }
        } else if "();&|\n".contains(c) {
            // && || | |& ; & newline and subshell brackets all separate commands
            if c == '(' { stack.push(')'); }
            if c == ')' { hidden = 4; } // a ")" with nothing open
            commands.push(vec![String::new()]);
        } else if c == ' ' || c == '\t' || c == '\r' {
            words.push(String::new()); // the end of a word
        } else {
            word.push(c);
        }
        i += 1;
    }
    if !stack.is_empty() { hidden = 4; }
    let mut result = Vec::new();
    for words in commands {
        let words: Vec<String> = words.into_iter().filter(|w| !w.is_empty()).collect();
        let n = words.iter().take_while(|w| is_assignment(w)).count(); // NAME=value is not the command
        if n > 0 && n < words.len() { hidden = hidden.max(2); }
        if !words.is_empty() { result.push(words[if n < words.len() { n } else { 0 }..].join(" ")); }
    }
    (result, hidden)
}

// A NAME=value word: a letter or _, then letters, digits or _, then "=".
fn is_assignment(word: &str) -> bool {
    let name = word.split_once('=').map_or("", |(name, _)| name);
    name.chars().enumerate().all(|(k, c)| c == '_' || c.is_ascii_alphabetic() || (k > 0 && c.is_ascii_digit()))
        && !name.is_empty()
}

// Resolve . and .. by text alone.
fn clean_path(path: &str) -> String {
    let absolute = path.starts_with('/');
    let mut stack: Vec<&str> = Vec::new();
    for segment in path.split('/') {
        if segment == ".." && stack.last().is_some_and(|s| *s != "..") {
            stack.pop();
        } else if !segment.is_empty() && segment != "." && (segment != ".." || !absolute) {
            stack.push(segment); // at the top of an absolute path, /.. is /
        }
    }
    let result = format!("{}{}", if absolute { "/" } else { "" }, stack.join("/"));
    if result.is_empty() { ".".to_string() } else { result }
}

// Clean the path, then make a path inside `root` relative to it.
fn normalise_path(path: &str, root: &str) -> String {
    let result = clean_path(path);
    if !root.is_empty() && result.starts_with('/') {
        let prefix = format!("{}/", clean_path(root).trim_end_matches('/'));
        if format!("{}/", result).starts_with(&prefix) {
            let rest = &result[prefix.len().min(result.len())..];
            return if rest.is_empty() { ".".to_string() } else { rest.to_string() }; // the root itself becomes "."
        }
    }
    result
}

// A normalised path outside the root: "..", or one that starts with "/" or "../".
fn outside(path: &str) -> bool {
    path.starts_with('/') || path == ".." || path.starts_with("../")
}

// The whole text must match. `*` is any characters; in a path it stops at "/", and `**` crosses "/".
fn matches(pattern: &str, text: &str, path: bool, anywhere: bool) -> bool {
    // A relative pattern never matches outside the root: a path that is "..", or starts with "/" or "../".
    if path && outside(text) && !outside(pattern) { return false; }
    let text = if anywhere { text.rsplit('/').next().unwrap_or(text) } else { text }; // the file name only
    let (p, t): (Vec<char>, Vec<char>) = (pattern.chars().collect(), text.chars().collect());
    let mut can = vec![false; t.len() + 1]; // can[j]: the pattern so far matches the first j characters
    can[0] = true;
    let mut i = 0;
    while i < p.len() {
        let c = p[i];
        let cross = c == '*' && (!path || p.get(i + 1) == Some(&'*'));
        i += if cross && path { 2 } else { 1 };
        let mut next = vec![false; t.len() + 1];
        for j in 0..=t.len() {
            next[j] = if c == '*' {
                can[j] || (j > 0 && next[j - 1] && (cross || t[j - 1] != '/'))
            } else {
                j > 0 && can[j - 1] && t[j - 1] == c
            };
        }
        can = next;
    }
    can[t.len()]
}
