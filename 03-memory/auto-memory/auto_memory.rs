// auto_memory - short notes the model keeps between sessions: a tool definition, its handler and the prompt text.
//
//   system += &format!("\n\n{}", memory_prompt("memory.md")?);       // at the start of a session
//   let reply = llm(&messages, &[auto_memory_tool(50, 200)])?;         // the definition the model reads
//   let result = auto_memory("memory.md", arguments, 50, 200)?;        // send result["text"] back as the tool result
//
// Returns {"notes", "text"} and rewrites the file, or Err with a text for the model. No model calls.
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};
use std::fmt::Display;
use std::fs;
use std::path::Path;

const ACTIONS: [&str; 3] = ["add", "update", "remove"];
const SPACE: &[char] = &[' ', '\t', '\r', '\n']; // what counts as whitespace, spelled out so all three languages agree
const MIN_CHARS: usize = 8; // shorter than this is a placeholder such as "ok" or "n/a", not a note
const MAX_QUOTE_CHARS: usize = 60; // model text quoted back in an error is cut to this
const NOTE_NAMES: [&str; 4] = ["fact", "content", "text", "memory"]; // what other tools call the note
const KEY_PREFIXES: [&str; 17] = ["sk-", "sk_", "rk_", "ghp_", "gho_", "ghu_", "ghs_", "github_pat_", "glpat-",
    "xoxb-", "xoxp-", "AKIA", "ASIA", "AIza", "hf_", "npm_", "eyJ"]; // well-known key and token starts
const SECRET_WORDS: [&str; 9] = ["password", "passwd", "secret", "token", "api_key", "apikey", "api-key",
    "access_key", "private_key"]; // a secret when followed by ":" or "=" and a value
const HEADER: &str = "# Memory\n";
const PROMPT: &str = "Notes saved in earlier sessions with the memory tool. They may be out of date, so check a note \
before relying on it, and update or remove it with the memory tool when it is wrong.\n\n";
const ERRORS: &[(&str, &str)] = &[ // every error text; each {} is filled in order
    ("not_json", "the arguments are not valid JSON. Send an object such as \
{\"action\": \"add\", \"note\": \"The tests need a local Redis server\"}."),
    ("not_object", "the arguments must be an object such as \
{\"action\": \"add\", \"note\": \"The tests need a local Redis server\"}."),
    ("no_action", "the arguments need an \"action\": \"add\", \"update\" or \"remove\"."),
    ("bad_action", "the action {} is not known. Use \"add\", \"update\" or \"remove\"."),
    ("renamed", "the note must be called \"note\". Rename {} to \"note\"."),
    ("no_note", "the {} action needs a \"note\" string with the text to save."),
    ("no_old", "the {} action needs an \"old\" string that quotes the saved note it applies to."),
    ("short", "the note is too short to be useful. Write one short sentence, such as \
\"The tests need a local Redis server\"."),
    ("long", "the note is {} characters long. Keep it to one line of at most {} characters."),
    ("secret", "the note looks like it holds a secret, such as a password, key or token. Never save secrets \
in memory. You may save where a secret is kept, such as \"The API key is in .env\"."),
    ("duplicate", "a saved note already says this: {}. Update or remove that note instead of saving it twice."),
    ("full", "memory is full ({} notes). Remove a note that is out of date, or update one, before adding another."),
    ("no_match", "no saved note matches {}. Quote words from the note as it is saved."),
    ("many_match", "{} matches {} saved notes. Quote more of the note so that only one matches."),
];

pub fn auto_memory_tool(max_notes: usize, max_chars: usize) -> Value {
    json!({
        "type": "function",
        "function": {
            "name": "memory",
            "description": format!("Save short notes that you will see again at the start of future sessions. \
Save facts that will still matter later and cannot be read from the project, such as the user's preferences, \
corrections the user gave you, or how to run the tests. Do not save secrets such as passwords, \
keys or tokens, and do not save details that only matter for the current task. \
action \"add\" saves note as a new note. \"update\" replaces the saved note quoted in old \
with note. \"remove\" deletes the saved note quoted in old. \
Each note is one line of at most {max_chars} characters, and at most {max_notes} notes are kept."),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ACTIONS},
                    "note": {"type": "string", "description": "The note, one line. Needed for add and update."},
                    "old": {"type": "string",
                            "description": "Words from the saved note to change or remove, enough to pick one."}
                },
                "required": ["action"]
            }
        }
    })
}

pub fn memory_prompt(path: &str) -> Result<String, String> {
    // The notes as text for the next session's prompt; "" when there are none.
    let notes = read_notes(path)?;
    if notes.is_empty() {
        return Ok(String::new());
    }
    Ok(PROMPT.to_string() + &notes.iter().map(|note| format!("- {note}")).collect::<Vec<_>>().join("\n"))
}

pub fn auto_memory(path: &str, arguments: &str, max_notes: usize, max_chars: usize) -> Result<Value, String> {
    if max_notes < 1 { return Err("auto_memory: max_notes must be 1 or more".to_string()); }
    if max_chars < MIN_CHARS { return Err(format!("auto_memory: max_chars must be {MIN_CHARS} or more")); }
    // 1. Parse the arguments: a JSON object with an action.
    let args: Value = serde_json::from_str(arguments).map_err(|_| fail("not_json", &[]))?;
    let Some(args) = args.as_object() else { return Err(fail("not_object", &[])) };
    let Some(given) = args.get("action").and_then(Value::as_str) else { return Err(fail("no_action", &[])) };
    let action = given.trim_matches(SPACE).to_lowercase();
    if !ACTIONS.contains(&action.as_str()) { return Err(fail("bad_action", &[&quote(given)])); }

    // 2. Read the saved notes, then check the new note: long enough, short enough, no secret.
    let notes = read_notes(path)?;
    let keys: Vec<String> = notes.iter().map(|saved| key(saved)).collect(); // the comparison form of each note
    let note = if action != "remove" { check_note(args, &action, max_chars)? } else { String::new() };
    // 3. Find the note that old quotes; remove may name it in note, since it can only mean that one.
    let mut target = usize::MAX;
    if action != "add" {
        let mut old = args.get("old").and_then(Value::as_str);
        if action == "remove" && old.is_none() { old = args.get("note").and_then(Value::as_str); }
        target = find_note(&keys, old, &action)?;
    }
    // 4. Refuse a repeat of another note, and a new note when memory is full.
    let same = if note.is_empty() { None } else { keys.iter().position(|k| *k == key(&note)) };
    if let Some(same) = same.filter(|same| *same != target) {
        return Err(fail("duplicate", &[&quote(&notes[same])]));
    }
    if action == "add" && notes.len() >= max_notes { return Err(fail("full", &[&notes.len()])); }

    // 5. Apply the change, write the whole file, and say what changed.
    let mut changed = notes.clone();
    let text = match action.as_str() {
        "add" => {
            changed.push(note.clone());
            format!("Added note: {note}")
        }
        "update" => {
            changed[target] = note.clone();
            format!("Updated note: {}\nIt now reads: {note}", notes[target])
        }
        _ => {
            changed.remove(target);
            format!("Removed note: {}", notes[target])
        }
    };
    write_notes(path, &changed)?;
    let text = format!("{text}\nMemory holds {} of {max_notes} notes.", changed.len());
    Ok(json!({"notes": changed, "text": text}))
}

fn check_note(args: &serde_json::Map<String, Value>, action: &str, max_chars: usize) -> Result<String, String> {
    let Some(raw) = args.get("note").and_then(Value::as_str) else {
        return Err(match NOTE_NAMES.iter().find(|name| args.get(**name).is_some_and(Value::is_string)) {
            Some(other) => fail("renamed", &[&quote(other)]),
            None => fail("no_note", &[&action]),
        });
    };
    let mut note = raw.split(SPACE).filter(|part| !part.is_empty()).collect::<Vec<_>>().join(" "); // one line
    if note.starts_with("- ") || note.starts_with("* ") {
        note = note[2..].to_string(); // small models often add a list bullet
    }
    let length = note.chars().count(); // code points, not bytes
    if length < MIN_CHARS || !note.chars().any(char::is_alphabetic) { return Err(fail("short", &[])); }
    if length > max_chars { return Err(fail("long", &[&length, &max_chars])); }
    if looks_secret(&note) { return Err(fail("secret", &[])); }
    Ok(note)
}

fn find_note(keys: &[String], old: Option<&str>, action: &str) -> Result<usize, String> {
    // The one note whose words equal old's, else the one that contains them in order.
    let wanted = old.map(key).unwrap_or_default();
    let Some(old) = old.filter(|_| !wanted.is_empty()) else { return Err(fail("no_old", &[&action])) };
    let mut found: Vec<usize> = (0..keys.len()).filter(|n| keys[*n] == wanted).collect();
    if found.is_empty() {
        let padded = format!(" {wanted} ");
        found = (0..keys.len()).filter(|n| format!(" {} ", keys[*n]).contains(&padded)).collect();
    }
    match found.len() {
        0 => Err(fail("no_match", &[&quote(old)])),
        1 => Ok(found[0]),
        count => Err(fail("many_match", &[&quote(old), &count])),
    }
}

fn looks_secret(note: &str) -> bool {
    // Simple patterns: a private key block, a well-known key prefix, a password in a URL, "password=...".
    if note.contains("-----BEGIN") {
        return true;
    }
    let token_char = |c: char| c.is_ascii_alphanumeric() || c == '-' || c == '_';
    for word in note.split(|c: char| !token_char(c)) { // runs of the characters keys and tokens are made of
        let digit = word.chars().any(|c| c.is_ascii_digit());
        if word.len() >= 20 && KEY_PREFIXES.iter().any(|p| word.starts_with(p)) && digit {
            return true;
        }
    }
    for word in note.split(' ') {
        let host = word.split_once("://").map_or("", |(_, rest)| rest.split('/').next().unwrap_or("")); // user:pw@host
        if host.contains('@') && host.split('@').next().unwrap_or("").contains(':') {
            return true;
        }
    }
    let lower = note.to_lowercase();
    for (start, _) in lower.char_indices() {
        for name in SECRET_WORDS {
            if lower[start..].starts_with(name) {
                let rest = lower[start + name.len()..].trim_start_matches([' ', '"', '\'']);
                let value = rest.get(1..).unwrap_or("").trim_start_matches([' ', '"', '\'']);
                let value_char = value.chars().next().is_some_and(|c| c.is_ascii_alphanumeric());
                if (rest.starts_with(':') || rest.starts_with('=')) && value_char {
                    return true;
                }
            }
        }
    }
    false
}

fn key(text: &str) -> String {
    // The comparison form: lower-case words of letters and digits, so case and punctuation do not matter.
    let lower = text.to_lowercase();
    lower.split(|c: char| !c.is_alphanumeric()).filter(|run| !run.is_empty()).collect::<Vec<_>>().join(" ")
}

fn read_notes(path: &str) -> Result<Vec<String>, String> {
    // Notes are "- " lines. Blank lines and headings are allowed; any other line means it is not our file.
    if !Path::new(path).exists() {
        return Ok(Vec::new());
    }
    let unreadable = || format!("auto_memory: cannot read {path} as UTF-8 text");
    let bytes = fs::read(path).map_err(|_| unreadable())?;
    let text = String::from_utf8(bytes).map_err(|_| unreadable())?;
    let mut notes = Vec::new();
    for line in text.strip_prefix('\u{feff}').unwrap_or(&text).split('\n') {
        let line = line.trim_matches(SPACE);
        if line.starts_with("- ") || line.starts_with("* ") {
            notes.push(line[2..].trim_matches(SPACE).to_string());
        } else if !line.is_empty() && !line.starts_with('#') {
            return Err(format!("auto_memory: {path} has a line that is not a note: {}. Give the memory tool \
a file of its own.", quote(line)));
        }
    }
    Ok(notes)
}

fn write_notes(path: &str, notes: &[String]) -> Result<(), String> {
    // Write a new file and rename it over the old one, so a crash never leaves half a file.
    let mut text = HEADER.to_string();
    if !notes.is_empty() {
        text += "\n";
        text += &notes.iter().map(|note| format!("- {note}\n")).collect::<String>();
    }
    let temp = format!("{path}.tmp");
    let written = fs::write(&temp, text).and_then(|()| fs::rename(&temp, path));
    written.map_err(|_| format!("auto_memory: cannot write {path}"))
}

fn quote(text: &str) -> String {
    // Model text as a JSON string, cut short so an error cannot flood the context. Cut by code points.
    let mut clipped: String = text.chars().take(MAX_QUOTE_CHARS).collect();
    if text.chars().count() > MAX_QUOTE_CHARS {
        clipped += "...";
    }
    Value::String(clipped).to_string()
}

fn fail(key_name: &str, values: &[&dyn Display]) -> String {
    // Fill each {} in order. Not format!, because the example JSON in the texts has braces of its own.
    let template = ERRORS.iter().find(|(k, _)| *k == key_name).map_or("", |(_, t)| t);
    let mut parts = template.split("{}");
    let mut out = format!("auto_memory: {}", parts.next().unwrap_or(""));
    for (part, value) in parts.zip(values) {
        out += &format!("{value}{part}");
    }
    out
}
