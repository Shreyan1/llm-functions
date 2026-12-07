// working_dirs - keep the folders an agent may work in, and check each path a file tool wants against them.
//
//   let mut state = start_dirs("/home/me/app", "/home/me", false)?;     // the project root; home for ~ and safety
//   state = add_dir(&state, "../shared-lib", false, 8)?["state"].clone(); // /add-dir; change_dir, remove_dir likewise
//   let verdict = check_path(&state, "src/main.py")?;                     // before any file tool runs
//   if verdict["allowed"] == true { fs::read_to_string(verdict["path"].as_str().unwrap_or(""))?; }
//
// state is {"dirs": [root, added...], "cwd", "home"}. Returns Err(String); check_path only for a broken state.
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};
use std::fmt::Display;
use std::fs;
use std::path::Path;

const MAX_PATH_CHARS: usize = 4096; // a path is model text, so it is capped
const MAX_QUOTE_CHARS: usize = 200; // model text quoted back in a message is cut to this
const ERRORS: &[(&str, &str)] = &[ // every error text; each {} is filled in order
    ("root", "the project root must be an absolute path."),
    ("home", "home must be an absolute path, or empty when there is none."),
    ("state", "state must be the object that start_dirs returned."),
    ("max_dirs", "max_dirs must be 1 or more."),
    ("empty", "the path is empty."),
    ("text", "the path has a NUL character or is longer than {} characters."),
    ("no_home", "{} starts with ~, but no home folder was given."),
    ("tilde_user", "{} starts with ~ but not ~/, and only your own home folder can be written as ~."),
    ("unresolved", "{} cannot be resolved, because {} is a broken link, a link loop or a folder that cannot be read."),
    ("not_found", "{} does not exist."),
    ("not_dir", "{} is a file, not a folder."),
    ("broad", "{} is the whole disk or holds the home folder, so it would open almost every file to the agent. \
               Add a narrower folder, or pass allow_broad to add it anyway."),
    ("too_many", "there are already {} working folders, the most allowed. Remove one first."),
    ("remove_root", "{} is the project root, which cannot be removed."),
    ("not_added", "{} is not an added working folder. {}"),
    ("outside", "{} is outside the working folders, because it resolves to {}. The working folders are {}."),
];

struct State { dirs: Vec<String>, cwd: String, home: String } // what check_state read from the state value

pub fn start_dirs(root: &str, home: &str, allow_broad: bool) -> Result<Value, String> {
    // 1. Resolve the project root and the home folder once. The root is always the first folder.
    if !root.starts_with('/') { return Err(fail("root", &[])); }
    if !home.is_empty() && !home.starts_with('/') { return Err(fail("home", &[])); }
    let real_home = if home.is_empty() { String::new() } else { resolve("/", "", home)?.0 };
    let start = State { dirs: Vec::new(), cwd: "/".to_string(), home: real_home.clone() };
    let real = folder(&start, root, allow_broad)?;
    Ok(json!({"dirs": [real], "cwd": real, "home": real_home}))
}

pub fn add_dir(state: &Value, path: &str, allow_broad: bool, max_dirs: usize) -> Result<Value, String> {
    // 4. Add a folder: nothing changes if a folder already holds it; added folders inside it are dropped.
    let s = check_state(state)?;
    if max_dirs < 1 { return Err(fail("max_dirs", &[])); }
    let real = folder(&s, path, allow_broad)?;
    let holder = holder_of(&s.dirs, &real);
    if !holder.is_empty() {
        let place = format!("inside the working folder {holder}");
        let place = if holder == real { "a working folder" } else { place.as_str() };
        return Ok(change(&s.dirs, &s, &s.cwd, format!("{real} is already {place}, so nothing changed.")));
    }
    let dropped: Vec<String> = s.dirs[1..].iter().filter(|d| inside(d, &real)).cloned().collect();
    let mut kept: Vec<String> = s.dirs.iter().filter(|d| !dropped.contains(d)).cloned().collect();
    if kept.len() >= max_dirs { return Err(fail("too_many", &[&kept.len()])); }
    let mut note = format!("Added {real}.");
    if !dropped.is_empty() {
        note += &format!(" It holds {}, so they were taken off the list.", dropped.join(", "));
    }
    kept.push(real);
    Ok(change(&kept, &s, &s.cwd, note))
}

pub fn remove_dir(state: &Value, path: &str) -> Result<Value, String> {
    // 5. Remove an added folder. If the current folder was inside it, go back to the project root.
    let s = check_state(state)?;
    let real = resolve(&s.cwd, &s.home, path)?.0;
    if real == s.dirs[0] { return Err(fail("remove_root", &[&quote(path)])); }
    if !s.dirs[1..].contains(&real) {
        let added = if s.dirs.len() > 1 { format!("The added folders are {}.", s.dirs[1..].join(", ")) }
                    else { "No folders were added.".to_string() };
        return Err(fail("not_added", &[&quote(path), &added]));
    }
    let kept: Vec<String> = s.dirs.iter().filter(|d| **d != real).cloned().collect();
    let mut note = format!("Removed {real}.");
    let mut cwd = s.cwd.clone();
    if holder_of(&kept, &cwd).is_empty() {
        cwd = kept[0].clone();
        note += &format!(" The current folder was inside it, so it is now the project root {cwd}.");
    }
    Ok(change(&kept, &s, &cwd, note))
}

pub fn change_dir(state: &Value, path: &str) -> Result<Value, String> {
    // 6. Move the current folder. It must be a folder inside one of the working folders.
    let s = check_state(state)?;
    let real = folder(&s, path, true)?;
    if holder_of(&s.dirs, &real).is_empty() {
        return Err(fail("outside", &[&quote(path), &real, &s.dirs.join(", ")]));
    }
    let note = format!("The current folder is now {real}.");
    Ok(change(&s.dirs, &s, &real, note))
}

pub fn check_path(state: &Value, path: &str) -> Result<Value, String> {
    // 7. The check before a file tool runs. A refusal is an answer with a reason for the model, not an error.
    let s = check_state(state)?;
    let real = match resolve(&s.cwd, &s.home, path) {
        Ok((real, _)) => real,
        Err(reason) => return Ok(json!({"allowed": false, "path": "", "folder": "", "reason": reason})),
    };
    let holder = holder_of(&s.dirs, &real);
    if !holder.is_empty() {
        return Ok(json!({"allowed": true, "path": real, "folder": holder, "reason": ""}));
    }
    let reason = fail("outside", &[&quote(path), &real, &s.dirs.join(", ")]);
    Ok(json!({"allowed": false, "path": real, "folder": "", "reason": reason}))
}

pub fn describe_dirs(state: &Value) -> Result<Value, String> {
    // 8. The list in the shapes other functions take, and one paragraph for the system prompt.
    let s = check_state(state)?;
    let last = s.dirs.len() - 1;
    let mut names = format!("{} (the project root)", s.dirs[0]);
    for d in s.dirs.iter().take(last).skip(1) { names += &format!(", {d}"); }
    if last > 0 { names += &format!(" and {}", s.dirs[last]); }
    let prompt = format!("You may read and change files only inside these working folders, {names}. Relative paths \
        start from the current folder, {}. A path outside these folders is refused, so if the task needs one, \
        ask the user to add it.", s.cwd);
    Ok(json!({"root": s.dirs[0], "writable": s.dirs, "cwd": s.cwd, "prompt": prompt}))
}

fn resolve(cwd: &str, home: &str, path: &str) -> Result<(String, bool), String> {
    // 2. Expand ~, join a relative path to cwd and remove . and .. from the text. Then follow links in the
    //    longest part that exists and keep the rest as written: a file about to be created does not exist yet.
    //    Returns (the real path, whether part of it is missing).
    if path.is_empty() { return Err(fail("empty", &[])); }
    if path.contains('\0') || path.chars().count() > MAX_PATH_CHARS { return Err(fail("text", &[&MAX_PATH_CHARS])); }
    let mut text = path.to_string();
    if path == "~" || path.starts_with("~/") {
        if home.is_empty() { return Err(fail("no_home", &[&quote(path)])); }
        text = format!("{home}{}", &path[1..]);
    } else if path.starts_with('~') {
        return Err(fail("tilde_user", &[&quote(path)]));
    }
    let joined = if text.starts_with('/') { text } else { format!("{cwd}/{text}") };
    let mut parts: Vec<&str> = Vec::new();
    for part in joined.split('/') {
        if part == ".." { parts.pop(); } else if !part.is_empty() && part != "." { parts.push(part); }
    }
    for i in (1..=parts.len()).rev() {
        let head = format!("/{}", parts[..i].join("/"));
        let Some(real) = fs::canonicalize(&head).ok().and_then(|p| p.to_str().map(String::from)) else {
            // it is there but cannot be followed, so where it leads is unknown
            if fs::symlink_metadata(&head).is_ok() { return Err(fail("unresolved", &[&quote(path), &head])); }
            continue;
        };
        let tail: String = parts[i..].iter().map(|p| format!("/{p}")).collect();
        let full = format!("{}{tail}", real.trim_end_matches('/'));
        return Ok((if full.is_empty() { "/".to_string() } else { full }, i < parts.len()));
    }
    Ok((format!("/{}", parts.join("/")), !parts.is_empty()))
}

fn folder(s: &State, path: &str, allow_broad: bool) -> Result<String, String> {
    // 3. A folder to work in: it exists, it is a folder, and it is not / or a folder that holds home.
    let (real, missing) = resolve(&s.cwd, &s.home, path)?;
    if missing { return Err(fail("not_found", &[&quote(path)])); }
    if !Path::new(&real).is_dir() { return Err(fail("not_dir", &[&quote(path)])); }
    if !allow_broad && (real == "/" || (!s.home.is_empty() && inside(&s.home, &real))) {
        return Err(fail("broad", &[&real]));
    }
    Ok(real)
}

fn check_state(state: &Value) -> Result<State, String> {
    let text = |key: &str| state[key].as_str().map(String::from);
    let dirs: Option<Vec<String>> = state["dirs"].as_array()
        .and_then(|a| a.iter().map(|d| d.as_str().filter(|d| d.starts_with('/')).map(String::from)).collect());
    match (dirs, text("cwd"), text("home")) {
        (Some(dirs), Some(cwd), Some(home)) if !dirs.is_empty() && cwd.starts_with('/') => {
            Ok(State { dirs, cwd, home })
        }
        _ => Err(fail("state", &[])),
    }
}

fn change(dirs: &[String], s: &State, cwd: &str, note: String) -> Value {
    // The result of add, remove and cd: the new state and a note for the user.
    json!({"state": {"dirs": dirs, "cwd": cwd, "home": s.home}, "note": note})
}

fn holder_of(dirs: &[String], real: &str) -> String {
    // The first folder that holds real, or "".
    dirs.iter().find(|d| inside(real, d)).cloned().unwrap_or_default()
}

fn inside(path: &str, folder: &str) -> bool {
    path == folder || path.starts_with(&format!("{}/", folder.trim_end_matches('/')))
}

fn quote(text: &str) -> String {
    // Model text as a JSON string, cut short so a message cannot flood the context.
    let kept: String = text.chars().take(MAX_QUOTE_CHARS).collect();
    Value::String(if kept.len() < text.len() { kept + "..." } else { kept }).to_string()
}

fn fail(key: &str, values: &[&dyn Display]) -> String {
    let template = ERRORS.iter().find(|(k, _)| *k == key).map_or("", |(_, t)| t);
    let mut parts = template.split("{}"); // filled in order, so braces in paths stay as they are
    let first = format!("working_dirs: {}", parts.next().unwrap_or(""));
    parts.zip(values).fold(first, |out, (part, value)| format!("{out}{value}{part}"))
}
