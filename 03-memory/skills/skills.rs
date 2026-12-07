// skills - find Agent Skills (folders with a SKILL.md), index them for the system prompt, load one by name.
//
//   let found = skills(&[project_skills, home_skills], 4000, 20000)?;    // earlier folders win a name clash
//   // add found["text"] to the system prompt and found["tool"] (null when there are no skills) to the tools
//   let result = load_skill(found["skills"].as_array().map_or(&[][..], |v| v), arguments, 20000)?;
//
// Returns {"text", "tool", "skills": [{"name", "description", "path"}], "skipped": [{"path", "reason"}]}.
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};
use std::collections::HashMap;
use std::fs;
use std::path::Path;

type Fields = HashMap<String, Option<String>>; // None: a broken quoted string

const SPACE: &[char] = &[' ', '\t', '\r', '\n']; // what counts as whitespace, spelled out so all three agree
const NAME_CHARS: &str = "abcdefghijklmnopqrstuvwxyz0123456789-";
const MAX_NAME_CHARS: usize = 64; // this limit and the next come from the Agent Skills specification
const MAX_DESCRIPTION_CHARS: usize = 1024;
const MIN_DESCRIPTION_CHARS: usize = 40; // the index shortens descriptions down to this, and only then drops skills
const LINE_EXTRA: usize = 5; // "\n- " before a name and ": " after it
const BLOCK: [&str; 6] = ["|", ">", "|-", ">-", "|+", ">+"]; // YAML block scalars: the text is on the lines below
const TRUE: [&str; 3] = ["true", "yes", "on"];
const INTRO: &str = "Skills are instructions for particular tasks. When a task matches a skill below, call load_skill \
with its name before you start, then follow the instructions it returns. Skills you can load:";

pub fn skills(folders: &[&str], max_index_chars: usize, max_skill_bytes: usize) -> Result<Value, String> {
    if max_index_chars < 1 {
        return Err("skills: max_index_chars must be 1 or more".to_string());
    }
    if max_skill_bytes < 1 {
        return Err("skills: max_skill_bytes must be 1 or more".to_string());
    }
    let (mut found, mut skipped) = (Vec::new(), Vec::new()); // found: (name, description, path)
    let mut owner: HashMap<String, String> = HashMap::new(); // name -> path of the skill that has it
    for folder in folders {
        // 1. List the skill folders: each visible subfolder holding a SKILL.md, in name order.
        if !Path::new(folder).is_dir() {
            continue; // agents look in several places, and most of them do not exist
        }
        let Ok(list) = fs::read_dir(folder) else {
            skipped.push(json!({"path": folder, "reason": "cannot be read"}));
            continue;
        };
        let mut entries: Vec<String> = list.flatten().map(|e| e.file_name().to_string_lossy().to_string()).collect();
        entries.sort();
        for entry in entries {
            let path = Path::new(folder).join(&entry).join("SKILL.md");
            if entry.starts_with('.') || !path.exists() {
                continue; // hidden folders such as .git, and files or folders that are not skills
            }
            let path = path.to_string_lossy().to_string();
            // 2. Read and check each skill. A bad one is reported and skipped, never fatal.
            let (fields, reason) = match read_skill(&path, max_skill_bytes) {
                Ok((fields, _)) => {
                    let why = check(&fields, &entry);
                    (fields, why)
                }
                Err(why) => (Fields::new(), why.to_string()),
            };
            let name = field(&fields, "name");
            let mut reason = reason;
            if let (true, Some(earlier)) = (reason.is_empty(), owner.get(&name)) {
                reason = format!("name already used by {earlier}"); // the earlier folder wins
            }
            if !reason.is_empty() {
                skipped.push(json!({"path": path, "reason": reason}));
                continue;
            }
            owner.insert(name.clone(), path.clone());
            found.push((name, field(&fields, "description"), path));
        }
    }
    let text = fit_index(&mut found, max_index_chars, &mut skipped);
    let tool = if found.is_empty() { Value::Null } else { load_skill_tool(&found) };
    let list: Vec<Value> = found.iter().map(|(n, d, p)| json!({"name": n, "description": d, "path": p})).collect();
    Ok(json!({"text": text, "tool": tool, "skills": list, "skipped": skipped}))
}

fn fit_index(found: &mut Vec<(String, String, String)>, max_chars: usize, skipped: &mut Vec<Value>) -> String {
    // 3. Fit the index into max_chars. Drop skills from the end only if 40 characters each will not fit,
    //    then cut the longest descriptions to one shared limit, so short ones stay whole.
    let size = |s: &str| s.chars().count();
    let mut base = size(INTRO) + found.iter().map(|s| LINE_EXTRA + size(&s.0)).sum::<usize>();
    let mut need = base + found.iter().map(|s| size(&s.1).min(MIN_DESCRIPTION_CHARS)).sum::<usize>();
    while need > max_chars {
        let Some(gone) = found.pop() else { break };
        skipped.push(json!({"path": gone.2, "reason": "no room in the index"}));
        base -= LINE_EXTRA + size(&gone.0);
        need -= LINE_EXTRA + size(&gone.0) + size(&gone.1).min(MIN_DESCRIPTION_CHARS);
    }
    if found.is_empty() {
        return String::new();
    }
    let (mut room, mut limit) = (max_chars - base, MAX_DESCRIPTION_CHARS);
    let mut lengths: Vec<usize> = found.iter().map(|s| size(&s.1)).collect();
    lengths.sort();
    for (i, &length) in lengths.iter().enumerate() {
        let share = room / (lengths.len() - i); // an even share for this and every longer one
        if length > share {
            limit = share;
            break;
        }
        room -= length;
    }
    let lines = found.iter().map(|(name, description, _)| format!("- {name}: {}", clip(description, limit)));
    std::iter::once(INTRO.to_string()).chain(lines).collect::<Vec<_>>().join("\n")
}

pub fn load_skill(found: &[Value], arguments: &str, max_skill_bytes: usize) -> Result<Value, String> {
    if max_skill_bytes < 1 {
        return Err("load_skill: max_skill_bytes must be 1 or more".to_string());
    }
    let first = found.first().ok_or("load_skill: there are no skills to load")?;
    let names: Vec<&str> = found.iter().filter_map(|s| s["name"].as_str()).collect();
    let names = names.join(", ");
    // 4. Read the name. Small models send "", a bare string, plain text, or "skill" in place of "name".
    let value = if arguments.trim_matches(SPACE).is_empty() {
        json!("")
    } else {
        serde_json::from_str(arguments).unwrap_or_else(|_| json!(arguments)) // not JSON: the text is the name
    };
    let value = match value.as_object() {
        Some(obj) => obj.get("name").filter(|v| v.is_string()).or_else(|| obj.get("skill")).cloned(),
        None => Some(value),
    };
    let asked = value.as_ref().and_then(Value::as_str).unwrap_or("").trim_matches(SPACE);
    if asked.is_empty() {
        let example = first["name"].as_str().unwrap_or("");
        let how = format!("load_skill needs a JSON object such as {{\"name\": \"{example}\"}}.");
        return Ok(json!({"name": "", "content": format!("{how} Skills you can load: {names}.")}));
    }
    // 5. Match it, forgiving case, a leading / $ or @, and spaces or underscores for hyphens.
    let key = asked.trim_start_matches(['/', '$', '@']).to_lowercase().replace([' ', '_'], "-");
    let Some(skill) = found.iter().find(|s| s["name"].as_str() == Some(key.as_str())) else {
        let content = format!("No skill is named \"{}\". Skills you can load: {names}.", clip(asked, 60));
        return Ok(json!({"name": "", "content": content}));
    };
    // 6. Read SKILL.md again, so edits since the start count, and return its body without the front matter.
    let (name, path) = (skill["name"].as_str().unwrap_or(""), skill["path"].as_str().unwrap_or(""));
    let body = match read_skill(path, max_skill_bytes) {
        Ok((_, body)) => body,
        Err(reason) => {
            let content = format!("The skill \"{name}\" could not be loaded: {reason}.");
            return Ok(json!({"name": "", "content": content}));
        }
    };
    let folder = Path::new(path).parent().map(|p| p.to_string_lossy().to_string()).unwrap_or_default();
    let head = format!("<skill name=\"{name}\">\nSkill folder: {folder}\n\
Relative paths in these instructions start from that folder.");
    Ok(json!({"name": name, "content": format!("{head}\n\n{body}\n</skill>")}))
}

fn load_skill_tool(found: &[(String, String, String)]) -> Value {
    // A fresh definition each call. The enum keeps the model to names that exist.
    let names: Vec<&str> = found.iter().map(|s| s.0.as_str()).collect();
    json!({"type": "function", "function": {
        "name": "load_skill",
        "description": "Load the full instructions of one skill listed in the system prompt. \
Call it when a task matches the skill's description, before you start the task.",
        "parameters": {"type": "object", "properties": {
            "name": {"type": "string", "enum": names, "description": "The skill's name, exactly as listed."}
        }, "required": ["name"]}
    }})
}

fn read_skill(path: &str, max_bytes: usize) -> Result<(Fields, String), &'static str> {
    // Returns (front matter fields, body) or the reason the file cannot be used.
    let file = Path::new(path);
    if !file.exists() {
        return Err("not found");
    }
    if !file.is_file() {
        return Err("not a file");
    }
    if fs::metadata(file).map(|m| m.len()).unwrap_or(u64::MAX) > max_bytes as u64 {
        return Err("over the size limit"); // checked before reading, so a huge file is never read
    }
    let data = fs::read(file).map_err(|_| "cannot be read")?;
    let text = String::from_utf8(data).map_err(|_| "not UTF-8 text")?;
    let text = text.strip_prefix('\u{feff}').unwrap_or(&text); // some Windows editors start files with a BOM
    let lines: Vec<&str> = text.split('\n').map(|line| line.strip_suffix('\r').unwrap_or(line)).collect();
    if lines[0].trim_end_matches(SPACE) != "---" {
        return Err("no front matter");
    }
    let closing = (1..lines.len()).find(|&i| lines[i].trim_end_matches(SPACE) == "---");
    let end = closing.ok_or("front matter is not closed")?;
    let body = lines[end + 1..].join("\n").trim_matches(SPACE).to_string();
    if body.is_empty() {
        return Err("no instructions after the front matter");
    }
    Ok((front_matter(&lines[1..end]), body))
}

fn front_matter(lines: &[&str]) -> Fields {
    // Top-level "key: value" lines; indented lines continue the key above. Enough YAML for these fields.
    let mut parts: HashMap<String, Vec<String>> = HashMap::new();
    let mut key = String::new();
    for line in lines {
        let trimmed = line.trim_matches(SPACE);
        if trimmed.is_empty() || trimmed.starts_with('#') {
            continue;
        }
        if line.starts_with([' ', '\t']) {
            if let Some(values) = parts.get_mut(&key) {
                values.push(trimmed.to_string());
            }
            continue;
        }
        let (name, value) = line.split_once(':').unwrap_or((line, "")); // only the first colon, so "Use when: ..."
        key = name.trim_matches(SPACE).to_string();
        parts.insert(key.clone(), vec![value.trim_matches(SPACE).to_string()]);
    }
    parts.into_iter().map(|(k, values)| (k, scalar(&values))).collect()
}

fn check(fields: &Fields, folder: &str) -> String {
    // The reason a skill breaks the specification, or "".
    for key in ["name", "description"] {
        if let Some(None) = fields.get(key) {
            return format!("{key} is not a valid quoted string");
        }
    }
    let (name, description) = (field(fields, "name"), field(fields, "description"));
    if name.is_empty() {
        return "no name".to_string();
    }
    if name.chars().count() > MAX_NAME_CHARS || name.starts_with('-') || name.ends_with('-') || name.contains("--")
        || name.chars().any(|c| !NAME_CHARS.contains(c)) {
        return "name must be 1 to 64 lowercase letters, digits and single hyphens".to_string();
    }
    if name != folder {
        return format!("name \"{name}\" does not match the folder name");
    }
    if description.is_empty() {
        return "no description".to_string();
    }
    if description.chars().count() > MAX_DESCRIPTION_CHARS {
        return "description is over 1024 characters".to_string();
    }
    if TRUE.contains(&field(fields, "disable-model-invocation").to_lowercase().as_str()) {
        return "disable-model-invocation is set".to_string();
    }
    String::new()
}

fn scalar(values: &[String]) -> Option<String> {
    // One YAML value as one line of text, or None for a broken quoted string.
    let joined = values.join(" ");
    let text = if joined.starts_with('"') {
        serde_json::from_str::<String>(&joined).ok()? // a JSON string is a YAML double-quoted string
    } else if joined.starts_with('\'') {
        if joined.chars().count() < 2 || !joined.ends_with('\'') {
            return None;
        }
        joined[1..joined.len() - 1].replace("''", "'")
    } else if BLOCK.contains(&values[0].as_str()) {
        values[1..].join(" ")
    } else {
        joined.split(" #").next().unwrap_or("").to_string() // a comment after a plain value
    };
    Some(text.split(SPACE).filter(|p| !p.is_empty()).collect::<Vec<_>>().join(" "))
}

fn field(fields: &Fields, key: &str) -> String {
    fields.get(key).cloned().flatten().unwrap_or_default()
}

fn clip(text: &str, limit: usize) -> String {
    if text.chars().count() <= limit {
        return text.to_string();
    }
    text.chars().take(limit - 3).collect::<String>() + "..."
}
