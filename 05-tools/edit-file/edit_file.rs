// edit_file - change a file by replacing one exact piece of its text: a tool definition and its handler.
//
//   let reply = llm(&messages, &[edit_file_tool()])?;               // the definition the model reads
//   edit_file("app.py", "PORT = 8080", "PORT = 9090", false, ".")?; // -> "Replaced 1 occurrence in app.py."
//   edit_file("notes.md", "", "# Notes\n", false, ".")?;             // empty old text: create a new file
//
// Returns a short text for the model, or Err with a text for the model too. No model calls.
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};
use std::collections::hash_map::RandomState;
use std::fmt::Display;
use std::fs;
use std::hash::BuildHasher;
use std::io::Write;
use std::path::{Component, Path, PathBuf};
use std::time::SystemTime;

pub fn edit_file_tool() -> Value {
    json!({
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "Change a file by replacing one exact piece of its text with new text. \
Copy old_text from the file exactly, with the same spaces, tabs and line breaks, \
and without line numbers. \
old_text must appear exactly once in the file: if it appears more than once, \
add more of the surrounding lines, or set replace_all to true to change every copy. \
Keep old_text short: the lines you change plus a line or two around them. \
To create a new file, leave old_text empty and put the whole file in new_text.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Path of the file, relative to the project directory."},
                    "old_text": {"type": "string", "description": "The exact text to replace, copied from the file."},
                    "new_text": {"type": "string", "description": "The text to put in its place."},
                    "replace_all": {"type": "boolean", "description": "Replace every copy of old_text. Default false."}
                },
                "required": ["path", "old_text", "new_text"]
            }
        }
    })
}

const SPACE: &[char] = &[' ', '\t', '\r', '\n']; // what counts as whitespace, spelled out so all three languages agree
const MAX_LINE_CHARS: usize = 200; // quoted lines are cut, so a minified file cannot flood the context
const ERRORS: &[(&str, &str)] = &[ // every error text; each {} is filled in order
    ("same", "old_text and new_text are the same, so there is nothing to change."),
    ("outside", "{} is outside the project directory; only files inside it can be edited."),
    ("missing", "{} does not exist. Check the path, or leave old_text empty to create a new file."),
    ("no_dir", "cannot create {} because its directory does not exist."),
    ("is_dir", "{} is a directory, not a file."),
    ("exists", "{} already exists, so old_text cannot be empty. Put the exact text you want to replace in old_text."),
    ("not_utf8", "{} is not valid UTF-8 text, so it cannot be edited with this tool."),
    ("many", "old_text appears {} times in {}. Include more of the surrounding lines in old_text so that it matches \
only one place, or set replace_all to true to change all {}."),
    ("loose", "old_text was not found exactly in {}, and if trailing whitespace is ignored it matches {} places. \
Copy old_text exactly and include more of the surrounding lines."),
    ("already", "old_text was not found in {}, but the file already contains new_text, so the edit seems to have \
been made already. Read the file before trying again."),
    ("numbers", "old_text was not found in {}. Its lines start with line numbers, which are shown when a file is \
read but are not part of the file. Remove them from old_text and new_text."),
    ("indent", "old_text was not found in {}. It matches the file from line {} if indentation is ignored, but line {} \
of the file is {} where old_text has {}. Copy tabs and spaces exactly."),
    ("near", "old_text was not found in {}. Line {} of the file contains its first line: {}. \
Read the file again and copy old_text exactly, including spaces and line breaks."),
    ("not_found", "old_text was not found in {}. \
Read the file again and copy old_text exactly, including spaces and line breaks."),
];

pub fn edit_file(path: &str, old: &str, new: &str, replace_all: bool, root: &str) -> Result<String, String> {
    // 1. Refuse an edit that changes nothing.
    if old == new { return Err(fail("same", &[])); }

    // 2. Resolve the path, following links, and refuse anything outside root.
    let target = resolve_inside(root, path)?;

    // 3. A missing file is created when old is empty; an existing file is never overwritten.
    if !target.exists() {
        if !old.is_empty() { return Err(fail("missing", &[&path])); }
        if !target.parent().is_some_and(Path::is_dir) { return Err(fail("no_dir", &[&path])); }
        save(&target, "", new.to_string(), "\n", path)?;
        return Ok(format!("Created {}.", path));
    }
    if target.is_dir() { return Err(fail("is_dir", &[&path])); }
    if old.is_empty() { return Err(fail("exists", &[&path])); }

    // 4. Read the file as UTF-8 and give the model's text the file's line endings.
    let data = fs::read(&target).map_err(|e| format!("edit_file: cannot read {}: {}", path, e))?;
    let text = String::from_utf8(data).map_err(|_| fail("not_utf8", &[&path]))?;
    let eol = if text.contains("\r\n") { "\r\n" } else { "\n" };
    let old = old.replace("\r\n", "\n").replace('\n', eol);
    let new = new.replace("\r\n", "\n").replace('\n', eol);
    if old == new { return Err(fail("same", &[])); }

    // 5. Exact match: exactly once, or every copy with replace_all.
    let count = text.matches(old.as_str()).count();
    if count > 1 && !replace_all { return Err(fail("many", &[&count, &path, &count])); }
    if count > 0 {
        save(&target, &text, text.replace(old.as_str(), &new), eol, path)?; // every copy, the only one when count is 1
        if count > 1 { return Ok(format!("Replaced {} occurrences in {}.", count, path)); }
        return Ok(format!("Replaced 1 occurrence in {}.", path));
    }

    // 6. Compare whole lines with trailing whitespace ignored. Applied only when exactly one place matches.
    let lines: Vec<&str> = text.split('\n').collect();
    let lf = old.replace("\r\n", "\n");
    let whole = lf.ends_with('\n'); // old ends with a line break, so the match takes the file's one too
    let wanted: Vec<&str> = lf.strip_suffix('\n').unwrap_or(&lf).split('\n').collect();
    let found = find_lines(&lines, &wanted, rstrip);
    if found.len() > 1 { return Err(fail("loose", &[&path, &found.len()])); }
    if let [i] = found[..] {
        let j = i + wanted.len();
        let start: usize = lines[..i].iter().map(|line| line.len() + 1).sum();
        let mut end = start + lines[i..j].iter().map(|line| line.len() + 1).sum::<usize>(); // past the last line
        // Stop before its line ending, unless old ends with one and a line follows.
        if !whole || j == lines.len() { end -= if lines[j - 1].ends_with('\r') { 2 } else { 1 }; }
        save(&target, &text, format!("{}{}{}", &text[..start], new, &text[end..]), eol, path)?;
        return Ok(format!("Replaced 1 occurrence in {} (matched after ignoring trailing whitespace).", path));
    }

    // 7. Explain the miss. Never repaired: a wrong guess would write garbage into the file.
    Err(explain_miss(&text, &lines, &wanted, &new, path))
}

fn resolve_inside(root: &str, path: &str) -> Result<PathBuf, String> {
    let open = |e: std::io::Error| format!("edit_file: cannot open {}: {}", path, e);
    let real_root = fs::canonicalize(root).map_err(|e| format!("edit_file: cannot open the project directory: {}", e))?;
    let mut target = normalise(&real_root.join(path));
    for _ in 0..40 { // follow links even to a missing file, so creating through one cannot escape root
        let Ok(link) = fs::read_link(&target) else { break }; // not a link
        target = normalise(&fs::canonicalize(target.parent().unwrap_or(&real_root)).map_err(open)?.join(link));
    }
    if target.exists() {
        target = fs::canonicalize(&target).map_err(open)?;
    } else if let Some(parent) = target.parent().filter(|parent| parent.is_dir()) {
        target = fs::canonicalize(parent).map_err(open)?.join(target.file_name().unwrap_or_default());
    }
    if !target.starts_with(&real_root) { return Err(fail("outside", &[&path])); }
    Ok(target)
}

fn explain_miss(text: &str, lines: &[&str], wanted: &[&str], new: &str, path: &str) -> String {
    //    a. The new text is already there: a small model repeating an edit that worked. Under 20 code points
    //       it would often be there by chance.
    if strip(new).chars().count() >= 20 && text.contains(new) { return fail("already", &[&path]); }
    //    b. Line numbers copied from a file listing.
    let unnumbered: Option<Vec<&str>> = wanted.iter().map(|line| without_line_number(line)).collect();
    if unnumbered.is_some_and(|unnumbered| !find_lines(lines, &unnumbered, rstrip).is_empty()) {
        return fail("numbers", &[&path]);
    }
    //    c. Different indentation: quote the first line that differs.
    if let [i] = find_lines(lines, wanted, strip)[..] {
        if let Some(k) = (0..wanted.len()).find(|&k| rstrip(lines[i + k]) != rstrip(wanted[k])) {
            let (have, want) = (quote(lines[i + k].strip_suffix('\r').unwrap_or(lines[i + k])), quote(wanted[k]));
            return fail("indent", &[&path, &(i + 1), &(i + k + 1), &have, &want]);
        }
    }
    //    d. Point at the first file line that contains the first non-blank line of old.
    let first = wanted.iter().map(|line| strip(line)).find(|line| !line.is_empty()).unwrap_or("");
    if let Some(n) = lines.iter().position(|line| !first.is_empty() && line.contains(first)) {
        return fail("near", &[&path, &(n + 1), &quote(lines[n].strip_suffix('\r').unwrap_or(lines[n]))]);
    }
    fail("not_found", &[&path])
}

fn normalise(path: &Path) -> PathBuf {
    // Remove "." and ".." without touching the disk, as Python's os.path.normpath does.
    let mut out = PathBuf::new();
    for part in path.components() {
        if part == Component::ParentDir {
            out.pop();
        } else if part != Component::CurDir {
            out.push(part);
        }
    }
    out
}

fn find_lines(lines: &[&str], wanted: &[&str], key: fn(&str) -> &str) -> Vec<usize> {
    // Start indexes where `wanted` equals consecutive `lines` once both go through `key`.
    let keys: Vec<&str> = wanted.iter().map(|line| key(line)).collect();
    if keys.iter().all(|k| k.is_empty()) { return Vec::new(); } // blank lines alone match far too many places
    let file_keys: Vec<&str> = lines.iter().map(|line| key(line)).collect();
    (0..(lines.len() + 1).saturating_sub(keys.len())).filter(|&i| file_keys[i..i + keys.len()] == keys[..]).collect()
}

fn without_line_number(line: &str) -> Option<&str> {
    // The line without a "  12\t", "12: " or "12| " prefix from a numbered listing; None if a non-blank line has none.
    if strip(line).is_empty() { return Some(line); }
    let digits = line.trim_start_matches(' ');
    let rest = digits.trim_start_matches(|c: char| c.is_ascii_digit());
    if rest.len() == digits.len() { return None; }
    let rest = rest.trim_start_matches(' ');
    if let Some(after) = rest.strip_prefix('\t') { return Some(after); }
    let after = rest.strip_prefix(['|', ':', '→'])?;
    Some(after.strip_prefix(' ').unwrap_or(after))
}

fn save(target: &Path, text: &str, mut result: String, eol: &str, path: &str) -> Result<(), String> {
    // Keep the final newline if the file had one: models often drop it when they edit the last line.
    if text.ends_with('\n') && !result.is_empty() && !result.ends_with('\n') { result.push_str(eol); }
    // Write a new file beside the target and rename it over, so a crash leaves the old file or the new one.
    // The temporary name is random, and create_new (O_EXCL) creates it only if nothing has that name, not even
    // a link, so a planted link cannot send the write outside the project.
    let random = RandomState::new().hash_one((std::process::id(), SystemTime::now()));
    let mut temp = target.as_os_str().to_owned();
    temp.push(format!(".{:016x}.edit-tmp", random));
    let error = |e: std::io::Error| format!("edit_file: cannot write {}: {}", path, e);
    let mut file = fs::OpenOptions::new().write(true).create_new(true).open(&temp).map_err(error)?;
    let saved = write_temp(&mut file, target, &result).and_then(|()| fs::rename(&temp, target));
    if let Err(e) = saved {
        if fs::symlink_metadata(&temp).is_ok() {
            fs::remove_file(&temp).map_err(error)?;
        }
        return Err(error(e));
    }
    Ok(())
}

fn write_temp(file: &mut fs::File, target: &Path, result: &str) -> std::io::Result<()> {
    // Through the open file, never by name again: keep the target's permissions, write, and flush to disk.
    if let Ok(old) = fs::metadata(target) {
        file.set_permissions(old.permissions())?;
    }
    file.write_all(result.as_bytes())?;
    file.sync_all()
}

fn fail(key: &str, values: &[&dyn Display]) -> String {
    let template = ERRORS.iter().find(|(k, _)| *k == key).map_or("", |(_, t)| t);
    let mut parts = template.split("{}");
    let mut out = format!("edit_file: {}", parts.next().unwrap_or(""));
    for (part, value) in parts.zip(values) {
        out += &format!("{}{}", value, part);
    }
    out
}

fn quote(line: &str) -> String {
    // The line as a JSON string, so a tab shows as \t. Cut by code points, as Python and TypeScript do.
    let cut: String = line.chars().take(MAX_LINE_CHARS).collect();
    Value::String(if cut.len() < line.len() { cut + " [...]" } else { cut }).to_string()
}

fn rstrip(line: &str) -> &str { line.trim_end_matches(SPACE) }
fn strip(line: &str) -> &str { line.trim_matches(SPACE) }
