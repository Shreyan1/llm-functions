// read_and_search - the read-only file tools for a model: read a file, search file contents, find files by name.
//
//   let reply = llm(&messages, &read_and_search_tools())?;            // the three definitions the model reads
//   let call = &reply["message"]["tool_calls"][0]["function"];
//   let (name, arguments) = (call["name"].as_str().unwrap_or(""), call["arguments"].as_str().unwrap_or(""));
//   let text = read_and_search(name, arguments, "/my/project", &LIMITS)?;
//
// Returns a text for the model, or Err with a text for the model too. No model calls. Every path stays inside root.
// Independent reference code. Not the source of any product.

use serde_json::{json, Map, Value};
use std::fmt::Display;
use std::fs;
use std::path::{Component, Path, PathBuf};

pub fn read_and_search_tools() -> Vec<Value> {
    let prop = |kind: &str, description: &str| json!({"type": kind, "description": description});
    let tool = |name: &str, description: &str, properties: Value, required: &str| json!({"type": "function",
        "function": {"name": name, "description": description,
            "parameters": {"type": "object", "properties": properties, "required": [required]}}});
    vec![
        tool("read_file", "Read a text file. Each line starts with its number and | , which are not part of the \
file. A long file comes in parts, and the reply says which start_line to read next.",
            json!({"path": prop("string", "Path of the file, relative to the project folder."),
                   "start_line": prop("integer", "First line to read, counting from 1. Default 1."),
                   "end_line": prop("integer", "Last line to read. Default: the end of the file.")}), "path"),
        tool("search_files", "Search inside files and list each matching line as path:line: text. pattern is a \
regular expression with . * + ? \\d \\w \\s ^ $ and |, but no ( ) or [ ], unless literal is true. A pattern with \
no capital letters ignores case. Skips .git, node_modules and the like.",
            json!({"pattern": prop("string", "What to look for, such as def main or TODO|FIXME."),
                   "path": prop("string", "File or folder to search in. Default: the whole project."),
                   "literal": prop("boolean", "Match pattern as plain text. Default false.")}), "pattern"),
        tool("find_files", "Find files by name in a folder and all the folders inside it, and list their paths. In \
pattern, * matches any run of characters and ? any one character, such as *.py or test_*.py. Case is ignored.",
            json!({"pattern": prop("string", "A file name pattern, such as *.py. Folders go in path."),
                   "path": prop("string", "Folder to look in. Default: the whole project.")}), "pattern"),
    ]
}

// The caps on what one call may look at and return. LIMITS holds the defaults.
pub struct Limits { pub max_lines: usize, pub max_bytes: usize, pub max_results: usize, pub max_files: usize }
pub const LIMITS: Limits = Limits { max_lines: 2000, max_bytes: 20000, max_results: 100, max_files: 20000 };

// One step of a pattern. kind 'c' reads one character that is in ranges (or not, when negate); '^' and '$' test
// the position instead. repeat is ' ' (once), '?', '*' or '+'.
struct Atom { kind: char, repeat: char, negate: bool, ranges: Vec<(i64, i64)> }

const MAX_LINE_CHARS: usize = 500; // a longer line is minified or generated, and would flood a small context
const MAX_QUOTE_CHARS: usize = 60; // model text quoted back in an error is cut to this
const CUT: &str = " [line cut]"; // the end of a line that was cut
const SKIP_DIRS: &[&str] = &[".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", ".tox", "target"];
const CLASSES: &[(char, &[(i64, i64)])] = &[('d', &[(48, 57)]), ('w', &[(48, 57), (65, 90), (95, 95), (97, 122)]),
    ('s', &[(9, 13), (32, 32)])];
const EXAMPLES: &[(&str, &str)] = &[("read_file", "{\"path\": \"src/app.py\"}"),
    ("search_files", "{\"pattern\": \"def main\"}"), ("find_files", "{\"pattern\": \"*.py\"}")];
const KINDS: &[(&str, &str)] = &[("string", "text in quotes"), ("boolean", "true or false, without quotes"),
    ("integer", "a line number of 1 or more, without quotes, such as 10")];
const ERRORS: &[(&str, &str)] = &[ // every error text; each {} is filled in order
    ("limits", "max_lines, max_bytes, max_results and max_files must each be 1 or more."),
    ("no_tool", "there is no tool called {}. The tools are read_file, search_files and find_files."),
    ("not_json", "the arguments are not a JSON object. Send one such as {}."),
    ("missing", "{} is missing or empty. Send arguments such as {}."),
    ("type", "{} must be {}."),
    ("outside", "{} is outside the project folder. Give a path inside it, relative to the project folder."),
    ("not_found", "{} does not exist. Use find_files to look for it by name."),
    ("is_dir", "{} is a folder, not a file. Use find_files with path {} to list its files."),
    ("binary", "{} is not a text file (it is not UTF-8, or it has zero bytes), so it cannot be shown."),
    ("order", "end_line {} is before start_line {}."),
    ("past_end", "start_line {} is past the end of {}, which has {} lines."),
    ("name_only", "the pattern {} has a /, but it matches file names only. Put the folder in path instead, such as \
{\"pattern\": \"*.py\", \"path\": \"src\"}."),
    ("syntax", "the pattern has {}, which is not supported. It may use . * + ? \\d \\w \\s ^ $ and |. \
Put \\ before a character to match it as itself, or set literal to true."),
];

pub fn read_and_search(name: &str, arguments: &str, root: &str, limits: &Limits) -> Result<String, String> {
    let caps = [limits.max_lines, limits.max_bytes, limits.max_results, limits.max_files];
    if caps.contains(&0) { return Err(fail("read_and_search", "limits", &[])); }
    // 1. Know the tool, and check its arguments: names, types and the required one.
    let Some(&(_, example)) = EXAMPLES.iter().find(|(tool, _)| *tool == name) else {
        return Err(fail("read_and_search", "no_tool", &[&quote(name)]));
    };
    let values = parse_arguments(name, arguments, example)?;
    let value = |key: &str| values.get(key).cloned().unwrap_or(Value::Null);

    // 2. Resolve the path, following links. Refuse a path that is missing or ends up outside root.
    let path = value("path").as_str().unwrap_or(".").to_string();
    let (real_root, rel, full) = resolve(name, root, &path)?;
    if name == "read_file" { return read_file(&value("start_line"), &value("end_line"), &path, &full, limits); }

    // 3. Walk the files in name order and keep each path, or each line, that matches.
    let (search, text) = (name == "search_files", value("pattern").as_str().unwrap_or("").to_string());
    let pattern = if search { compile_pattern(&text, value("literal") == true)? } else { glob(&text)? };
    let fold = !text.chars().any(|c| c.is_ascii_uppercase()); // smart case: no capitals, so case is ignored
    let (files, stopped) = walk(&real_root, &rel, full.is_dir(), limits.max_files);
    let mut rows: Vec<String> = Vec::new();
    for file in &files {
        if !search && matches(&pattern, file.rsplit('/').next().unwrap_or(""), true) { rows.push(file.clone()); }
        let lines = if search { read_lines(&real_root.join(file)).unwrap_or_default() } else { Vec::new() };
        for (n, line) in lines.iter().enumerate() { // a file that is not text is skipped
            let hit = rows.len() <= limits.max_results && matches(&pattern, line, fold);
            if hit { rows.push(format!("{}:{}: {}", file, n + 1, clip(line, MAX_LINE_CHARS, CUT))); }
        }
        if rows.len() > limits.max_results { break; } // one more than is shown, so the reply can say there are more
    }

    // 4. Cut the list to max_results and max_bytes, and say what was left out.
    let shown = fit(&rows[..rows.len().min(limits.max_results)], limits.max_bytes);
    let place = if path == "." { "the project" } else { &path };
    let none = format!("{} {} in {place}.", if search { "No matches for" } else { "No files match" }, quote(&text));
    let mut out = if shown > 0 { rows[..shown].to_vec() } else { vec![none] };
    let (what, max_files) = (if search { "matches" } else { "files" }, limits.max_files);
    if shown < rows.len() { out.push(format!("[Showing only the first {shown} {what}. Narrow the path or pattern.]")); }
    if stopped { out.push(format!("[Looked at only {max_files} files and folders, so some {what} may be missing.]")); }
    Ok(out.join("\n"))
}

fn parse_arguments(name: &str, arguments: &str, example: &str) -> Result<Map<String, Value>, String> {
    let tools = read_and_search_tools();
    let tool = tools.iter().map(|tool| &tool["function"]).find(|tool| tool["name"] == name).unwrap_or(&Value::Null);
    let text = if arguments.trim().is_empty() { "{}" } else { arguments.trim() }; // some servers send ""
    let parsed: Value = serde_json::from_str(text).unwrap_or(Value::Null); // not JSON: reported on the next line
    let args = parsed.as_object().ok_or_else(|| fail(name, "not_json", &[&example]))?;
    let mut values = Map::new();
    for (key, schema) in tool["parameters"]["properties"].as_object().into_iter().flatten() {
        let kind = schema["type"].as_str().unwrap_or("");
        let mut value = args.get(key).cloned().unwrap_or(Value::Null);
        let whole = value.as_f64().filter(|f| value.is_f64() && f.fract() == 0.0 && f.abs() < 1e15);
        if let Some(whole) = whole { value = json!(whole as i64); } // 10.0, which JSON allows for 10
        if value.is_null() || value == "" {
            let required = tool["parameters"]["required"][0] == key.as_str();
            if required { return Err(fail(name, "missing", &[key, &example])); }
            continue; // left out: the default is used
        }
        let line = value.as_i64().is_some_and(|n| (1..1_000_000_000).contains(&n));
        let actual = match value { _ if line => "integer", Value::Bool(_) => "boolean", Value::String(_) => "string",
            _ => "" };
        let words = KINDS.iter().find(|(k, _)| *k == kind).map_or("", |(_, words)| words);
        if actual != kind { return Err(fail(name, "type", &[key, &words])); }
        values.insert(key.clone(), value);
    }
    Ok(values)
}

fn resolve(name: &str, root: &str, path: &str) -> Result<(PathBuf, String, PathBuf), String> {
    let real_root = fs::canonicalize(root).map_err(|e| format!("{name}: cannot open the project folder: {e}"))?;
    // Remove . and .. on paper, as Python's normpath does; then follow links, as one may lead outside.
    let joined = real_root.join(path).components().fold(PathBuf::new(), |mut out, part| {
        if part == Component::ParentDir { out.pop(); } else if part != Component::CurDir { out.push(part); }
        out
    });
    let full = if joined.exists() { fs::canonicalize(&joined).unwrap_or(joined) } else { joined };
    if !full.starts_with(&real_root) { return Err(fail(name, "outside", &[&path])); }
    if !full.exists() { return Err(fail(name, "not_found", &[&path])); }
    let rel = full.strip_prefix(&real_root).map(|rel| rel.to_string_lossy().replace('\\', "/")).unwrap_or_default();
    Ok((real_root, rel, full))
}

fn read_file(start: &Value, end: &Value, path: &str, full: &Path, limits: &Limits) -> Result<String, String> {
    // Number the lines from start_line, at most max_lines of them and max_bytes in all, and say what is left.
    if full.is_dir() { return Err(fail("read_file", "is_dir", &[&path, &quote(path)])); }
    let (start, end) = (start.as_u64().unwrap_or(1) as usize, end.as_u64().map(|end| end as usize));
    let Some(lines) = read_lines(full) else { return Err(fail("read_file", "binary", &[&path])) };
    if let Some(end) = end.filter(|&end| end < start) { return Err(fail("read_file", "order", &[&end, &start])); }
    if start > lines.len() { return Err(fail("read_file", "past_end", &[&start, &path, &lines.len()])); }
    let last = end.map_or(lines.len(), |end| end.min(lines.len()));
    let stop = last.min(start + limits.max_lines - 1);
    let width = stop.to_string().len();
    let number = |n: usize| format!("{n:>width$}| {}", clip(&lines[n - 1], MAX_LINE_CHARS, CUT));
    let mut rows: Vec<String> = (start..=stop).map(number).collect();
    rows.truncate(fit(&rows, limits.max_bytes));
    let (shown, total) = (start + rows.len() - 1, lines.len());
    let more = (shown < last).then(|| format!(" Call read_file with start_line {} to read more.", shown + 1));
    let more = more.unwrap_or_default();
    if start > 1 || shown < total { rows.push(format!("[Showing lines {start}-{shown} of {total}.{more}]")); }
    Ok(rows.join("\n"))
}

fn read_lines(full: &Path) -> Option<Vec<String>> {
    // The lines of a UTF-8 text file without their line endings, or None if it is not text.
    let text = String::from_utf8(fs::read(full).ok()?).ok().filter(|text| !text.contains('\0'))?;
    if text.is_empty() { return Some(Vec::new()); }
    let body = text.strip_suffix('\n').unwrap_or(&text); // the text after the last line ending is not a line
    Some(body.split('\n').map(|line| line.strip_suffix('\r').unwrap_or(line).to_string()).collect())
}

fn walk(real_root: &Path, start: &str, is_dir: bool, max_files: usize) -> (Vec<String>, bool) {
    // Files under start, depth first in name order. Links are not followed and SKIP_DIRS are not entered.
    let (mut stack, mut files, mut added) = (vec![(start.to_string(), is_dir)], Vec::new(), 0);
    for _ in 0..=max_files { // each pass takes one entry, and at most max_files are ever added
        let Some((current, dir)) = stack.pop() else { break };
        if !dir { files.push(current); continue; }
        let Ok(found) = fs::read_dir(real_root.join(&current)) else { continue }; // an unreadable folder is left out
        let mut entries: Vec<(String, bool)> = found.flatten().filter_map(|entry| { // file_type does not follow links
            let kind = entry.file_type().ok().filter(|kind| kind.is_file() || kind.is_dir())?;
            Some((entry.file_name().to_string_lossy().into_owned(), kind.is_dir()))
        }).collect();
        entries.sort_by(|a, b| b.0.cmp(&a.0)); // reversed, so the first name is taken first
        for (entry, sub) in entries {
            if added < max_files && !(sub && SKIP_DIRS.contains(&entry.as_str())) {
                added += 1;
                stack.push((if current.is_empty() { entry } else { format!("{current}/{entry}") }, sub));
            }
        }
    }
    (files, added == max_files)
}

fn compile_pattern(pattern: &str, literal: bool) -> Result<Vec<Vec<Atom>>, String> {
    // Alternatives, each a list of atoms.
    let chars: Vec<char> = pattern.chars().collect();
    if literal { return Ok(vec![chars.iter().map(|&c| atom('c', ' ', false, &[(c as i64, c as i64)])).collect()]); }
    let (mut alternatives, mut atoms, mut i) = (Vec::new(), Vec::<Atom>::new(), 0);
    for _ in 0..chars.len() { // each pass reads at least one character
        if i >= chars.len() { break; }
        let (c, after) = (chars[i], chars.get(i + 1).copied());
        i += 1;
        if c == '|' { alternatives.push(std::mem::take(&mut atoms)); continue; }
        let last = atoms.last_mut().filter(|a| "*+?".contains(c) && a.kind == 'c' && (a.repeat == ' ' || c == '?'));
        if let Some(last) = last { last.repeat = if last.repeat == ' ' { c } else { last.repeat }; continue; } // lazy
        let class = CLASSES.iter().find(|(k, _)| Some(*k) == after && c == '\\').map(|(_, ranges)| ranges.to_vec());
        let problem = if "*+?".contains(c) { format!("a {c} that has nothing to repeat") }
            else if "()[]".contains(c) || c == '{' && after.is_some_and(|a| a.is_ascii_digit()) { c.to_string() }
            else if c == '\\' && class.is_none() && after.map_or(true, |a| a.is_ascii_alphanumeric()) {
                format!("\\{}", after.map(String::from).unwrap_or_default()) } else { String::new() };
        if !problem.is_empty() { return Err(fail("search_files", "syntax", &[&problem])); }
        if c == '\\' { i += 1; } // ^ or $, . for any character, \d \w \s, a character after \, or a plain character
        let code = if c == '\\' { after.unwrap_or(c) } else { c } as i64;
        let ranges = class.unwrap_or(if "^$.".contains(c) { Vec::new() } else { vec![(code, code)] });
        atoms.push(atom(if "^$".contains(c) { c } else { 'c' }, ' ', c == '.', &ranges));
    }
    alternatives.push(atoms);
    Ok(alternatives)
}

fn glob(pattern: &str) -> Result<Vec<Vec<Atom>>, String> {
    // A file name pattern as atoms: * reads any run of characters and ? any one. A leading **/ is dropped,
    // because every folder is looked in anyway.
    let name = pattern.strip_prefix("**/").unwrap_or(pattern);
    if name.contains('/') { return Err(fail("find_files", "name_only", &[&quote(name)])); }
    let one = |c: char| match c { '*' => atom('c', '*', true, &[]), '?' => atom('c', ' ', true, &[]),
        _ => atom('c', ' ', false, &[(c as i64, c as i64)]) };
    let middle = name.chars().map(one);
    Ok(vec![[atom('^', ' ', false, &[])].into_iter().chain(middle).chain([atom('$', ' ', false, &[])]).collect()])
}

fn atom(kind: char, repeat: char, negate: bool, ranges: &[(i64, i64)]) -> Atom {
    Atom { kind, repeat, negate, ranges: ranges.to_vec() }
}

fn matches(alternatives: &[Vec<Atom>], line: &str, fold: bool) -> bool {
    // Each alternative runs as a set of states over the line at once: no backtracking, so no slow patterns.
    let chars: Vec<char> = line.chars().collect();
    for atoms in alternatives {
        let mut active = vec![false; atoms.len() + 1];
        for pos in 0..=chars.len() {
            let after = chars.get(pos).copied(); // None at the end of the line
            active[0] = true; // a match may start at any position
            let code = after.map_or(-1, |c| c as i64);
            let other = if fold && after.is_some_and(|c| c.is_ascii_alphabetic()) { code ^ 32 } else { code }; // ASCII
            for (i, atom) in atoms.iter().enumerate() { // steps that read nothing only go forward
                let edge = atom.kind == '^' && pos == 0 || atom.kind == '$' && after.is_none();
                if active[i] && (atom.repeat == '?' || atom.repeat == '*' || edge) { active[i + 1] = true; }
            }
            if active[atoms.len()] { return true; }
            let mut step = vec![false; atoms.len() + 1];
            for (i, atom) in atoms.iter().enumerate() {
                let hit = atom.ranges.iter().any(|&(lo, hi)| (lo..=hi).contains(&code) || (lo..=hi).contains(&other));
                if !active[i] || atom.kind != 'c' || after.is_none() || atom.negate == hit { continue; }
                step[i + 1] = true;
                step[i] = step[i] || atom.repeat == '*' || atom.repeat == '+'; // stay, to read another
            }
            active = step;
        }
    }
    false
}

fn fit(rows: &[String], max_bytes: usize) -> usize {
    // How many of the first rows fit in max_bytes of UTF-8, one line each; at least one, so a reply is never empty.
    let mut size = 0;
    rows.iter().position(|row| { size += row.len() + 1; size > max_bytes }).map_or(rows.len(), |count| count.max(1))
}

fn clip(text: &str, max_chars: usize, mark: &str) -> String {
    // text cut to max_chars code points, with mark added when it was cut.
    let kept: String = text.chars().take(max_chars).collect();
    if kept.len() < text.len() { kept + mark } else { kept }
}

fn quote(text: &str) -> String {
    Value::String(clip(text, MAX_QUOTE_CHARS, "...")).to_string() // as JSON, cut so an error cannot flood the context
}

fn fail(name: &str, key: &str, values: &[&dyn Display]) -> String {
    let template = ERRORS.iter().find(|(k, _)| *k == key).map_or("", |(_, t)| t);
    let mut parts = template.split("{}"); // filled in order; not format!, because the texts hold braces of their own
    let first = format!("{name}: {}", parts.next().unwrap_or(""));
    parts.zip(values).fold(first, |out, (part, value)| format!("{out}{value}{part}"))
}
