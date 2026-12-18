// checkpoints - undo for an agent's file edits, one checkpoint per user prompt.
//
//   begin(".checkpoints", "p3", messages.len(), 100)?;                   // the user sent prompt 3
//   before_write(".checkpoints", "/work/app", "src/a.py")?;              // in the edit tool, before it writes
//   let out = rewind(".checkpoints", "/work/app", "p3", Some(&messages))?;   // files and conversation
//
// store: directory holding index.json and copies/. root: absolute project path; paths outside it are
// refused. Paths are POSIX, contents bytes. rewind returns {"restored", "deleted"} (+ "messages").
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};
use std::collections::hash_map::RandomState;
use std::collections::BTreeMap;
use std::fs;
use std::hash::BuildHasher;
use std::io::Write;
use std::path::Path;
use std::time::SystemTime;

pub fn begin(store: &str, id: &str, message_index: usize, max_checkpoints: usize) -> Result<Vec<String>, String> {
    if max_checkpoints == 0 {
        return Err("checkpoints: max_checkpoints must be at least 1".to_string());
    }
    // 1. Open an empty checkpoint for this prompt.
    let mut index = load_index(store)?;
    let mut checkpoints = index["checkpoints"].as_array().cloned().unwrap_or_default();
    if checkpoints.iter().any(|c| c["id"] == id) {
        return Err(format!("checkpoints: checkpoint already exists: {}", id));
    }
    checkpoints.push(json!({ "files": [], "id": id, "message_index": message_index }));
    // 2. Drop the oldest checkpoints over the cap, with their copies; return their ids.
    let excess = checkpoints.len().saturating_sub(max_checkpoints);
    let dropped: Vec<Value> = checkpoints.drain(..excess).collect();
    index["checkpoints"] = Value::Array(checkpoints);
    delete_copies(store, &dropped)?;
    save_index(store, &index)?;
    Ok(dropped.iter().map(|c| c["id"].as_str().unwrap_or("").to_string()).collect())
}

pub fn before_write(store: &str, root: &str, path: &str) -> Result<bool, String> {
    // 1. Make the path relative to root; refuse anything outside it or through a link.
    let rel = relative_path(root, path)?;
    check_links(root, &rel, true)?;
    let mut index = load_index(store)?;
    let last = match index["checkpoints"].as_array() {
        Some(c) if !c.is_empty() => c.len() - 1,
        _ => return Err("checkpoints: no checkpoint has been started".to_string()),
    };
    // 2. First touch wins: a later copy would hold the agent's own half-finished edit.
    if index["checkpoints"][last]["files"].as_array().into_iter().flatten().any(|f| f["path"] == rel.as_str()) {
        return Ok(false);
    }
    // 3. Copy the file's bytes to copies/<n>, or record null if it does not exist.
    let full = Path::new(root).join(&rel);
    let mut saved = Value::Null;
    if let Ok(meta) = fs::metadata(&full) {
        if !meta.is_file() {
            return Err(format!("checkpoints: not a file: {}", rel));
        }
        let number = index["next_copy"].as_u64().unwrap_or(1);
        index["next_copy"] = json!(number + 1);
        let copies = Path::new(store).join("copies");
        fs::create_dir_all(&copies).map_err(io)?;
        let copy = copies.join(number.to_string());
        if fs::symlink_metadata(&copy).is_ok() {
            fs::remove_file(&copy).map_err(io)?; // a leftover, or a planted link: removed, never written through
        }
        write_new(&copy, &fs::read(&full).map_err(io)?)?;
        saved = json!(number.to_string());
    }
    // 4. Write the index after the copy, so it never names a copy that is missing.
    if let Some(files) = index["checkpoints"][last]["files"].as_array_mut() {
        files.push(json!({ "path": rel, "saved": saved }));
    }
    save_index(store, &index)?;
    Ok(true)
}

pub fn rewind(store: &str, root: &str, checkpoint_id: &str, messages: Option<&[Value]>) -> Result<Value, String> {
    // 1. Find the checkpoint; it and every later one are undone.
    let mut index = load_index(store)?;
    let mut checkpoints = index["checkpoints"].as_array().cloned().unwrap_or_default();
    let position = match checkpoints.iter().position(|c| c["id"] == checkpoint_id) {
        Some(p) => p,
        None => return Err(format!("checkpoints: unknown checkpoint: {}", checkpoint_id)),
    };
    let undone = checkpoints.split_off(position);

    // 2. Walk newest to oldest, so for each path the oldest saved state wins.
    // A BTreeMap iterates in UTF-8 byte order, which is code point order.
    let mut wanted: BTreeMap<&str, Option<&str>> = BTreeMap::new();
    for checkpoint in undone.iter().rev() {
        for f in checkpoint["files"].as_array().into_iter().flatten() {
            wanted.insert(f["path"].as_str().unwrap_or(""), f["saved"].as_str());
        }
    }

    // 3. In sorted order: write the copy back, or delete a file that did not exist then.
    //    Every path is checked first, so a linked folder refuses the rewind before anything changes,
    //    and again just before it is changed, in case a folder was swapped for a link meanwhile.
    for rel in wanted.keys() {
        check_links(root, rel, false)?;
    }
    let mut restored = Vec::new();
    let mut deleted = Vec::new();
    for (rel, saved) in wanted {
        let full = Path::new(root).join(rel);
        check_links(root, rel, false)?;
        let Some(saved) = saved else {
            if fs::symlink_metadata(&full).is_ok() {
                fs::remove_file(&full).map_err(io)?;
                deleted.push(rel);
            }
            continue;
        };
        let data = fs::read(Path::new(store).join("copies").join(saved)).map_err(io)?;
        // A new file: never write through a link or into a hard-linked file.
        if fs::symlink_metadata(&full).is_ok_and(|m| m.file_type().is_symlink() || m.is_file()) {
            fs::remove_file(&full).map_err(io)?;
        }
        if let Some(parent) = full.parent() {
            fs::create_dir_all(parent).map_err(io)?;
        }
        check_links(root, rel, false)?;
        write_new(&full, &data)?;
        restored.push(rel);
    }

    // 4. Discard the undone checkpoints: they describe a timeline that no longer exists.
    delete_copies(store, &undone)?;
    index["checkpoints"] = Value::Array(checkpoints);
    save_index(store, &index)?;

    // 5. Cut the conversation to just before that prompt, if messages were given.
    let mut result = json!({ "restored": restored, "deleted": deleted });
    if let Some(messages) = messages {
        let cut = (undone[0]["message_index"].as_u64().unwrap_or(0) as usize).min(messages.len());
        result["messages"] = Value::Array(messages[..cut].to_vec());
    }
    Ok(result)
}

pub fn list_checkpoints(store: &str) -> Result<Value, String> {
    // Oldest first, each with the sorted paths it saved.
    let index = load_index(store)?;
    let mut out = Vec::new();
    for c in index["checkpoints"].as_array().into_iter().flatten() {
        let paths = c["files"].as_array().into_iter().flatten().map(|f| f["path"].as_str().unwrap_or(""));
        let mut files: Vec<&str> = paths.collect();
        files.sort();
        out.push(json!({ "id": c["id"], "message_index": c["message_index"], "files": files }));
    }
    Ok(Value::Array(out))
}

fn relative_path(root: &str, path: &str) -> Result<String, String> {
    // Worked out on the text; check_links then looks at the disk.
    if !root.starts_with('/') {
        return Err(format!("checkpoints: root must be an absolute path: {}", root));
    }
    let root_parts = normalise(root);
    let full = if path.starts_with('/') { path.to_string() } else { format!("{}/{}", root, path) };
    let parts = normalise(&full);
    if parts.len() <= root_parts.len() || parts[..root_parts.len()] != root_parts[..] {
        return Err(format!("checkpoints: path is outside the root: {}", path));
    }
    Ok(parts[root_parts.len()..].join("/"))
}

fn check_links(root: &str, rel: &str, last: bool) -> Result<(), String> {
    // Refuse a symbolic link in a folder of the path (or the file itself, if last): it could lead outside root.
    let parts: Vec<&str> = rel.split('/').collect();
    for i in 1..parts.len() + usize::from(last) {
        let prefix = parts[..i].join("/");
        if fs::symlink_metadata(Path::new(root).join(&prefix)).is_ok_and(|m| m.file_type().is_symlink()) {
            return Err(format!("checkpoints: path goes through a symbolic link: {}", prefix));
        }
    }
    Ok(())
}

fn normalise(path: &str) -> Vec<&str> {
    // Split an absolute path into parts, dropping "" and "." and applying "..".
    let mut parts = Vec::new();
    for part in path.split('/') {
        if part == ".." {
            parts.pop();
        } else if !part.is_empty() && part != "." {
            parts.push(part);
        }
    }
    parts
}

fn io(e: std::io::Error) -> String {
    format!("checkpoints: {}", e)
}

fn load_index(store: &str) -> Result<Value, String> {
    let path = Path::new(store).join("index.json");
    if !path.exists() {
        return Ok(json!({ "checkpoints": [], "next_copy": 1 }));
    }
    let text = fs::read_to_string(&path).map_err(io)?;
    serde_json::from_str(&text).map_err(|e| format!("checkpoints: index.json is not valid JSON: {}", e))
}

fn save_index(store: &str, index: &Value) -> Result<(), String> {
    // Keys are alphabetical everywhere, so the file is byte-identical whichever language wrote it.
    // Written to a temporary file with a random name and renamed, so a crash mid-write cannot corrupt the index.
    fs::create_dir_all(store).map_err(io)?;
    let text = serde_json::to_string_pretty(index).map_err(|e| format!("checkpoints: {}", e))?;
    let random = RandomState::new().hash_one((std::process::id(), SystemTime::now()));
    let temp = Path::new(store).join(format!("index.json.{:016x}.tmp", random));
    let path = Path::new(store).join("index.json");
    write_new(&temp, (text + "\n").as_bytes())?;
    fs::rename(&temp, &path).map_err(io)
}

fn write_new(path: &Path, data: &[u8]) -> Result<(), String> {
    // Create the file only if nothing has that name, not even a link (O_EXCL), so a write never follows a link.
    let mut file = fs::OpenOptions::new().write(true).create_new(true).open(path).map_err(io)?;
    file.write_all(data).map_err(io)
}

fn delete_copies(store: &str, checkpoints: &[Value]) -> Result<(), String> {
    for f in checkpoints.iter().filter_map(|c| c["files"].as_array()).flatten() {
        if let Some(saved) = f["saved"].as_str() {
            let copy = Path::new(store).join("copies").join(saved);
            if copy.exists() {
                fs::remove_file(&copy).map_err(io)?;
            }
        }
    }
    Ok(())
}
