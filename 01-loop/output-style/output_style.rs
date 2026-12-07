// output_style - turn the user's choice of reply style into the style section of the system prompt.
//
//   let style = output_style("concise", 4000)?;             // a built-in name, or the path of a style file
//   let role = format!("{CORE}\n\n{}", style["section"].as_str().unwrap_or(""));  // CORE: safety, tool rules
//   let next = switch_style(&prompt, section, "explanatory", 4000)?;  // mid-session: new prompt, so a cache miss
//   let found = list_styles(".agents/output-styles", 4000)?;  // built-ins, then the folder's *.md files
//
// Returns {"name", "description", "path", "section"}; switch_style adds "prompt" and "changed".
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};
use std::collections::HashMap;
use std::fs;
use std::path::Path;

const SPACE: &[char] = &[' ', '\t', '\r', '\n']; // spelled out, so all three languages strip the same characters
const HEADING: &str = "# How to write your replies\n\n\
These rules change only how you write your replies. Every rule above still applies.\n\n";
const BUILT_IN: [(&str, &str, &str); 3] = [ // (name, description, text): each replaces the others
    ("default", "Clear, complete replies: the result first, then the detail.",
     "Start with the answer or the result, then give the detail that supports it. Use short paragraphs, \
and lists where there are several items. Put code, commands and file paths in backticks. After a \
change, say what you changed and how you checked it. If you are not sure of something, say so."),
    ("concise", "Short replies: the result first, no preamble or recap.",
     "Keep replies short. The first sentence gives the result or the answer, and a simple question gets \
one to three sentences. Leave out greetings, step-by-step narration and closing summaries. Still \
write in full whatever the user asks for, and any error, failing test or warning they need in \
order to act safely."),
    ("explanatory", "Adds a short Why: note on the choices behind each change.",
     "Start with the answer or the result, and put code, commands and file paths in backticks. Then add \
a short note that starts with \"Why:\" and gives one to three points on the choices you made and \
what in this project led to them, one sentence each. Leave the note out of one-line answers."),
];
const KEYS: [&str; 2] = ["name", "description"];
const MAX_NAME_CHARS: usize = 64;
const MAX_DESCRIPTION_CHARS: usize = 200;

pub fn output_style(choice: &str, max_bytes: usize) -> Result<Value, String> {
    if max_bytes < 1 {
        return Err("output_style: max_bytes must be 1 or more".to_string());
    }
    if choice.trim_matches(SPACE).is_empty() {
        return Err("output_style: choice must not be empty".to_string());
    }
    // 1. A built-in name, in any letter case, gives its fixed text.
    for (name, description, text) in BUILT_IN {
        if choice.trim_matches(SPACE).to_lowercase() == name {
            return Ok(json!({"name": name, "description": description, "path": "",
                             "section": format!("{HEADING}{text}")}));
        }
    }
    // 2. Anything else is the path of a style file.
    if !Path::new(choice).exists() {
        let names: Vec<&str> = BUILT_IN.iter().map(|b| b.0).collect();
        return Err(format!("output_style: no built-in style or style file named \"{choice}\". \
Built-in styles: {}", names.join(", ")));
    }
    read_style(choice, max_bytes).map_err(|reason| format!("output_style: {choice}: {reason}"))
}

pub fn list_styles(folder: &str, max_bytes: usize) -> Result<Value, String> {
    if max_bytes < 1 {
        return Err("list_styles: max_bytes must be 1 or more".to_string());
    }
    let mut styles: Vec<Value> = BUILT_IN.iter()
        .map(|(name, description, _)| json!({"name": name, "description": description, "path": ""}))
        .collect();
    let mut skipped: Vec<Value> = Vec::new();
    let mut owner: HashMap<String, String> = HashMap::new(); // lower-case name -> path of the file that has it
    // 5. List the folder's own *.md files in name order, one level deep. A missing folder is no error.
    if !Path::new(folder).is_dir() {
        return Ok(json!({"styles": styles, "skipped": skipped}));
    }
    let Ok(list) = fs::read_dir(folder) else {
        return Ok(json!({"styles": styles, "skipped": [{"path": folder, "reason": "cannot be read"}]}));
    };
    let mut entries: Vec<String> = list.flatten().map(|e| e.file_name().to_string_lossy().to_string()).collect();
    entries.sort();
    for entry in entries {
        if entry.starts_with('.') || !entry.ends_with(".md") {
            continue; // hidden files such as editor backups, and files that are not styles
        }
        let path = Path::new(folder).join(&entry).to_string_lossy().to_string();
        // 6. Read each file. A bad one is skipped with its reason, never fatal; the first of a name wins.
        let reason = match read_style(&path, max_bytes) {
            Err(why) => why,
            Ok(style) => {
                let name = style["name"].as_str().unwrap_or("").to_string();
                if let Some(earlier) = owner.get(&name.to_lowercase()) {
                    format!("the name \"{name}\" is already used by {earlier}")
                } else {
                    owner.insert(name.to_lowercase(), path.clone());
                    styles.push(json!({"name": name, "description": style["description"], "path": path}));
                    continue;
                }
            }
        };
        skipped.push(json!({"path": path, "reason": reason}));
    }
    Ok(json!({"styles": styles, "skipped": skipped}))
}

pub fn switch_style(prompt: &str, current: &str, choice: &str, max_bytes: usize) -> Result<Value, String> {
    // 7. The current section must be in the prompt exactly once, or the swap could hit the wrong text.
    let count = if current.is_empty() { 0 } else { prompt.matches(current).count() };
    if count == 0 {
        return Err("switch_style: the current style section is not in the system prompt".to_string());
    }
    if count > 1 {
        return Err("switch_style: the current style section is in the system prompt more than once".to_string());
    }
    // 8. Swap in the new section. A changed prompt means the next request misses the prompt cache.
    let mut style = output_style(choice, max_bytes)?;
    let new_prompt = prompt.replacen(current, style["section"].as_str().unwrap_or(""), 1);
    let changed = new_prompt != prompt;
    style["prompt"] = json!(new_prompt);
    style["changed"] = json!(changed);
    Ok(style)
}

fn read_style(path: &str, max_bytes: usize) -> Result<Value, String> {
    // 3. Read the file: size checked before reading, UTF-8, front matter between two "---" lines.
    //    Returns the style or the reason the file cannot be used.
    let file = Path::new(path);
    if !file.is_file() {
        return Err("not a file".to_string());
    }
    let size = fs::metadata(file).map(|m| m.len()).map_err(|_| "cannot be read".to_string())?;
    if size > max_bytes as u64 {
        return Err(format!("the file is {size} bytes, over the limit of {max_bytes}"));
    }
    let data = fs::read(file).map_err(|_| "cannot be read".to_string())?;
    let text = String::from_utf8(data).map_err(|_| "not UTF-8 text".to_string())?;
    let text = text.strip_prefix('\u{feff}').unwrap_or(&text); // some Windows editors start files with a BOM
    let lines: Vec<&str> = text.split('\n').map(|line| line.strip_suffix('\r').unwrap_or(line)).collect();
    if lines[0].trim_matches(SPACE) != "---" {
        return Err("no front matter: the first line must be \"---\"".to_string());
    }
    let closing = (1..lines.len()).find(|&i| lines[i].trim_matches(SPACE) == "---");
    let end = closing.ok_or("the front matter is not closed with a \"---\" line")?;
    let fields = front_matter(&lines, end)?;
    // 4. Check the fields and the body; the body becomes the section.
    let name = fields.get("name").cloned().unwrap_or_default();
    let description = fields.get("description").cloned().unwrap_or_default();
    if name.is_empty() {
        return Err("no name in the front matter".to_string());
    }
    if name.chars().count() > MAX_NAME_CHARS {
        return Err(format!("the name is over {MAX_NAME_CHARS} characters"));
    }
    if BUILT_IN.iter().any(|b| b.0 == name.to_lowercase()) {
        return Err(format!("the name \"{name}\" is already a built-in style"));
    }
    if description.is_empty() {
        return Err("no description in the front matter".to_string());
    }
    if description.chars().count() > MAX_DESCRIPTION_CHARS {
        return Err(format!("the description is over {MAX_DESCRIPTION_CHARS} characters"));
    }
    let body = lines[end + 1..].join("\n").trim_matches(SPACE).to_string();
    if body.is_empty() {
        return Err("no instructions after the front matter".to_string());
    }
    Ok(json!({"name": name, "description": description, "path": path, "section": format!("{HEADING}{body}")}))
}

fn front_matter(lines: &[&str], end: usize) -> Result<HashMap<String, String>, String> {
    // Plain "key: value" lines between lines[0] and lines[end]; blank lines and # comments are skipped.
    // Returns the fields or the reason. Line numbers in reasons count from 1, as editors do.
    let mut fields: HashMap<String, String> = HashMap::new();
    for (i, line) in lines.iter().enumerate().take(end).skip(1) {
        if line.trim_matches(SPACE).is_empty() || line.starts_with('#') {
            continue;
        }
        let Some((key, value)) = line.split_once(':') else { // only the first colon, so values may hold colons
            return Err(format!("line {} of the front matter is not \"key: value\"", i + 1));
        };
        let (key, mut value) = (key.trim_matches(SPACE), value.trim_matches(SPACE));
        if key.is_empty() || line.starts_with([' ', '\t']) {
            return Err(format!("line {} of the front matter is not \"key: value\"", i + 1));
        }
        if !KEYS.contains(&key) {
            return Err(format!("unknown key \"{key}\" on line {}. The keys are name and description", i + 1));
        }
        if fields.contains_key(key) {
            return Err(format!("\"{key}\" is given twice"));
        }
        let quote = value.chars().next().filter(|c| *c == '"' || *c == '\'');
        if let (Some(q), true) = (quote, value.chars().count() >= 2) {
            if value.ends_with(q) {
                value = value[1..value.len() - 1].trim_matches(SPACE); // one pair of quotes, without escapes
            }
        }
        fields.insert(key.to_string(), value.to_string());
    }
    Ok(fields)
}
