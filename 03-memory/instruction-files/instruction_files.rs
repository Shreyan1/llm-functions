// instruction_files - find the project instruction files an agent should load and merge them into one text.
//
//   let found = instruction_files("/home/me/repo/api", "/home/me/repo", &["AGENTS.md"], &[], &[], 16384, 4)?;
//   let found = instruction_files(cwd, root, &["CLAUDE.md", "AGENTS.md"], &[user_claude_md], &[], 16384, 4)?;
//   system_prompt += &format!("\n\n{}", found["text"].as_str().unwrap_or(""));
//
// Returns {"text", "files": [{"path", "text"}], "skipped": [{"path", "reason"}]}: merged text and a report.
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};
use std::collections::HashSet;
use std::fs;
use std::path::{Component, Path, PathBuf};

const SPACE: &[char] = &[' ', '\t', '\r', '\n']; // spelled out so all three languages strip the same characters

struct State {
    root: PathBuf,
    allowed: Vec<PathBuf>,
    left: usize,
    max_depth: usize,
    seen: HashSet<PathBuf>,
    files: Vec<(String, String)>, // (path, text)
    skipped: Vec<Value>,
}

pub fn instruction_files(cwd: &str, root: &str, names: &[&str], user_files: &[&str], allow: &[&str],
                         max_bytes: usize, max_depth: usize) -> Result<Value, String> {
    // 1. Check the arguments, since each of these would silently load nothing.
    if names.is_empty() || names.iter().any(|name| name.is_empty()) {
        return Err("instruction_files: names must list at least one file name".to_string());
    }
    if max_bytes < 1 {
        return Err("instruction_files: max_bytes must be 1 or more".to_string());
    }
    for (what, path) in [("root", root), ("cwd", cwd)] {
        if !Path::new(path).is_dir() {
            return Err(format!("instruction_files: {} is not a folder: {}", what, path));
        }
    }
    let real_root = real_path(Path::new(root));
    let real_cwd = real_path(Path::new(cwd));
    let Ok(rel) = real_cwd.strip_prefix(&real_root) else {
        return Err("instruction_files: cwd is not inside root".to_string());
    };

    // 2. List the candidates: the user files first, then each folder from root down to cwd.
    let mut folders = vec![real_root.clone()];
    for part in rel.components() {
        let next = folders[folders.len() - 1].join(part);
        folders.push(next);
    }
    let mut groups: Vec<Vec<PathBuf>> = vec![user_files.iter().map(PathBuf::from).collect()];
    groups.extend(folders.iter().map(|folder| names.iter().map(|name| folder.join(name)).collect()));

    // 3. In each group the first usable file wins; any other file there is reported as shadowed.
    let mut allowed = vec![real_root.clone()];
    allowed.extend(allow.iter().map(|a| real_path(Path::new(a))));
    let mut st = State { root: real_root, allowed, left: max_bytes, max_depth, seen: HashSet::new(),
                         files: Vec::new(), skipped: Vec::new() };
    for (n, group) in groups.iter().enumerate() {
        let mut used = String::new();
        for path in group {
            if !path.exists() {
                continue; // most folders have no instruction file
            }
            if !used.is_empty() && st.seen.contains(&real_path(path)) {
                continue; // the same file through a link, such as CLAUDE.md linked to AGENTS.md
            }
            if !used.is_empty() {
                let name = label(&st, &real_path(path));
                st.skipped.push(json!({"path": name, "reason": format!("shadowed by {}", used)}));
            } else if load_tree(&mut st, path, n == 0) {
                used = label(&st, &real_path(path));
            }
        }
    }
    let blocks: Vec<String> = st.files.iter().map(|(path, text)| format!("Instructions from {}:\n\n{}", path, text))
        .collect();
    let files: Vec<Value> = st.files.iter().map(|(path, text)| json!({"path": path, "text": text})).collect();
    Ok(json!({"text": blocks.join("\n\n"), "files": files, "skipped": st.skipped}))
}

fn load_tree(st: &mut State, top: &Path, trusted: bool) -> bool {
    // 4. Load one file, then the files it includes, depth first. Returns whether the top file counts as used.
    let mut queue: Vec<(PathBuf, usize)> = vec![(top.to_path_buf(), 0)];
    let mut i = 0;
    while i < queue.len() { // each include is a line of a loaded file, and loaded bytes are capped
        let (path, depth) = queue[i].clone();
        i += 1;
        let real = real_path(&path);
        let name = label(st, &real);
        let (text, size) = match load_file(st, &real, depth, trusted && depth == 0) {
            Ok(found) => found,
            Err(why) => {
                st.skipped.push(json!({"path": name, "reason": why}));
                if depth == 0 {
                    return why == "already included"; // its text is in already, so the folder is covered
                }
                continue;
            }
        };
        let folder = real.parent().map(Path::to_path_buf).unwrap_or_default();
        st.seen.insert(real);
        st.files.push((name, text.trim_matches(SPACE).to_string()));
        st.left -= size;
        if trusted && depth == 0 {
            st.allowed.push(folder.clone()); // the user's own file may include its neighbours
        }
        // 5. Includes go straight after the file that names them, so the merged text keeps their order.
        let found: Vec<(PathBuf, usize)> = includes(&text).iter().map(|p| (folder.join(p), depth + 1)).collect();
        queue.splice(i..i, found);
    }
    true
}

fn load_file(st: &State, real: &Path, depth: usize, trusted: bool) -> Result<(String, usize), &'static str> {
    // Returns (text, size in bytes) or the reason it was skipped.
    if !real.exists() {
        return Err("not found");
    }
    if !trusted && !st.allowed.iter().any(|folder| real.starts_with(folder)) {
        return Err("outside the allowed folders");
    }
    if st.seen.contains(real) {
        return Err("already included"); // a cycle, or a file reached twice
    }
    if depth > st.max_depth {
        return Err("include depth over the limit");
    }
    if !real.is_file() {
        return Err("not a file");
    }
    let size = fs::metadata(real).map(|m| m.len()).unwrap_or(u64::MAX);
    if size > st.left as u64 {
        return Err("over the size limit"); // checked before reading, so a huge file is never read
    }
    let data = fs::read(real).map_err(|_| "cannot be read")?;
    let size = data.len();
    let text = String::from_utf8(data).map_err(|_| "not UTF-8 text")?;
    let text = text.strip_prefix('\u{feff}').unwrap_or(&text).to_string(); // some Windows editors write a BOM
    if text.trim_matches(SPACE).is_empty() {
        return Err("empty");
    }
    Ok((text, size))
}

fn includes(text: &str) -> Vec<String> {
    // Paths from lines that hold only @path, outside fenced code blocks.
    let mut found = Vec::new();
    let mut fenced = false;
    for line in text.split('\n') {
        let line = line.trim_matches(SPACE);
        if line.starts_with("```") || line.starts_with("~~~") {
            fenced = !fenced;
        } else if !fenced && line.chars().count() > 1 && line.starts_with('@') && !line.contains([' ', '\t']) {
            found.push(line[1..].to_string());
        }
    }
    found
}

fn real_path(path: &Path) -> PathBuf {
    // Links resolved for a file that exists; a missing one is only tidied, so it can still be named.
    if let Ok(real) = fs::canonicalize(path) {
        return real;
    }
    let mut out = PathBuf::new();
    for part in path.components() {
        match part {
            Component::ParentDir => {
                out.pop();
            }
            Component::CurDir => {}
            other => out.push(other),
        }
    }
    out
}

fn label(st: &State, real: &Path) -> String {
    real.strip_prefix(&st.root).unwrap_or(real).to_string_lossy().into_owned()
}
