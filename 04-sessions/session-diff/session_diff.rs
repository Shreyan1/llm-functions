// session_diff - every file the agent changed this session, as one unified diff per file.
//
//   let saved = BTreeMap::from([("src/a.py".into(), Some("/store/copies/1".into())), ("notes.md".into(), None)]);
//   let out = session_diff("/work/app", &saved, 1_000_000, 1_000)?;
//   println!("{}", out["summary"].as_str().unwrap_or(""));      // a line per file, then the total
//
// saved: path relative to root -> file holding its bytes before the agent first changed it, or None
// if it did not exist then. Returns {files, added, removed, summary}; unchanged files are left out.
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::fs;
use std::path::Path;

type Edit<'a> = (char, &'a str); // (' ' | '-' | '+', line)

const CONTEXT: usize = 3; // unchanged lines shown around each change, as in diff -u and git diff
const BINARY: &str = "binary or not UTF-8, not diffed";
const ENDINGS: &str = "only line endings changed";
const NO_NEWLINE: &str = "\\ No newline at end of file\n";

pub fn session_diff(
    root: &str,
    saved: &BTreeMap<String, Option<String>>,
    max_bytes: usize,
    max_changes: usize,
) -> Result<Value, String> {
    if max_bytes < 1 {
        return Err("session_diff: max_bytes must be at least 1".to_string());
    }
    if max_changes < 1 {
        return Err("session_diff: max_changes must be at least 1".to_string());
    }
    let (mut files, mut added, mut removed) = (Vec::new(), 0, 0);
    // 1. Take the paths in sorted order (code point order, the same in all three languages).
    for (path, copy) in saved {
        // 2. Read the saved copy and the file as it is now. Skip it if nothing differs.
        let mut before = None;
        if let Some(copy) = copy {
            if !Path::new(copy).is_file() {
                return Err(format!("session_diff: saved copy not found: {copy}"));
            }
            before = Some(fs::read(copy).map_err(|e| e.to_string())?);
        }
        let full = format!("{root}/{path}");
        let after = if Path::new(&full).is_file() { Some(fs::read(&full).map_err(|e| e.to_string())?) } else { None };
        if before == after {
            continue;
        }
        let entry = diff_file(path, before.as_deref(), after.as_deref(), max_bytes, max_changes);
        added += entry["added"].as_u64().unwrap_or(0);
        removed += entry["removed"].as_u64().unwrap_or(0);
        files.push(entry);
    }
    // 7. One summary line per file, then the total.
    let mut lines = Vec::new();
    for f in &files {
        let note = f["note"].as_str().unwrap_or("");
        let counts = if note.is_empty() { format!("+{} -{}", f["added"], f["removed"]) } else { format!("({note})") };
        lines.push(format!("{} {} {counts}", f["status"].as_str().unwrap_or(""), f["path"].as_str().unwrap_or("")));
    }
    let plural = if files.len() == 1 { "" } else { "s" };
    let total = format!("{} file{plural} changed, +{added} -{removed}", files.len());
    lines.push(if files.is_empty() { "no files changed".to_string() } else { total });
    Ok(json!({"files": files, "added": added, "removed": removed, "summary": lines.join("\n")}))
}

fn diff_file(path: &str, before: Option<&[u8]>, after: Option<&[u8]>, max_bytes: usize, max_changes: usize) -> Value {
    // 3. The status follows from which side is missing.
    let status = if before.is_none() { "added" } else if after.is_none() { "deleted" } else { "changed" };
    let entry = |added: usize, removed: usize, note: &str, diff: &str| {
        json!({"path": path, "status": status, "added": added, "removed": removed, "note": note, "diff": diff})
    };
    let (old, new) = (before.unwrap_or(b""), after.unwrap_or(b""));
    // 4. Report, but do not diff, content that is too big, binary, or differs only in line endings.
    if old.len().max(new.len()) > max_bytes {
        return entry(0, 0, &format!("too large to diff, over {max_bytes} bytes"), "");
    }
    let (Some(old_text), Some(new_text)) = (decode(old), decode(new)) else {
        return entry(0, 0, BINARY, "");
    };
    if status == "changed" && old_text.replace("\r\n", "\n") == new_text.replace("\r\n", "\n") {
        return entry(0, 0, ENDINGS, "");
    }
    // 5. Find the shortest edit script, giving up beyond max_changes lines added plus removed.
    let a: Vec<&str> = old_text.split_inclusive('\n').collect(); // each line keeps its "\n", and "\r\n" stays
    let b: Vec<&str> = new_text.split_inclusive('\n').collect();
    let Some(script) = edit_script(&a, &b, max_changes) else {
        return entry(0, 0, &format!("too large to diff, over {max_changes} lines changed"), "");
    };
    let plus = script.iter().filter(|e| e.0 == '+').count();
    let minus = script.iter().filter(|e| e.0 == '-').count();
    // 6. Write the headers and the hunks. An empty file added or emptied has no hunks.
    let mut head = if before.is_none() { "--- /dev/null\n".to_string() } else { format!("--- a/{path}\n") };
    head += &if after.is_none() { "+++ /dev/null\n".to_string() } else { format!("+++ b/{path}\n") };
    let hunks = render_hunks(&script);
    entry(plus, minus, "", &if hunks.is_empty() { hunks } else { head + &hunks })
}

fn decode(data: &[u8]) -> Option<&str> {
    // A NUL byte or invalid UTF-8 means binary: a line diff of it would be noise.
    if data.contains(&0) {
        return None;
    }
    std::str::from_utf8(data).ok()
}

fn edit_script<'a>(a: &[&'a str], b: &[&'a str], max_changes: usize) -> Option<Vec<Edit<'a>>> {
    // Myers' greedy algorithm: v[k] is the furthest x reached on diagonal k = x - y after d edits.
    if a.is_empty() || b.is_empty() {
        return Some(a.iter().map(|l| ('-', *l)).chain(b.iter().map(|l| ('+', *l))).collect());
    }
    let (n, m) = (a.len() as isize, b.len() as isize);
    let limit = (n + m).min(max_changes as isize);
    let off = limit + 1;
    let mut v = vec![0isize; (2 * limit + 3) as usize];
    let mut trace: Vec<Vec<isize>> = Vec::new();
    for d in 0..=limit {
        trace.push(v.clone());
        for k in (-d..=d).step_by(2) {
            let down = k == -d || (k != d && v[(off + k - 1) as usize] < v[(off + k + 1) as usize]);
            let mut x = if down { v[(off + k + 1) as usize] } else { v[(off + k - 1) as usize] + 1 };
            let mut y = x - k;
            while x < n && y < m && a[x as usize] == b[y as usize] {
                (x, y) = (x + 1, y + 1);
            }
            v[(off + k) as usize] = x;
            if x >= n && y >= m {
                return Some(backtrack(a, b, &trace, off));
            }
        }
    }
    None
}

fn backtrack<'a>(a: &[&'a str], b: &[&'a str], trace: &[Vec<isize>], off: isize) -> Vec<Edit<'a>> {
    // Walk the saved rounds from the end back to the start, one edit per round.
    let mut script: Vec<Edit> = Vec::new();
    let (mut x, mut y) = (a.len() as isize, b.len() as isize);
    for d in (1..trace.len() as isize).rev() {
        let (v, k) = (&trace[d as usize], x - y);
        let down = k == -d || (k != d && v[(off + k - 1) as usize] < v[(off + k + 1) as usize]);
        let px = if down { v[(off + k + 1) as usize] } else { v[(off + k - 1) as usize] };
        let py = px - if down { k + 1 } else { k - 1 };
        while x > px && y > py {
            (x, y) = (x - 1, y - 1);
            script.push((' ', a[x as usize]));
        }
        if down {
            y -= 1;
            script.push(('+', b[y as usize]));
        } else {
            x -= 1;
            script.push(('-', a[x as usize]));
        }
    }
    script.extend((0..x as usize).rev().map(|i| (' ', a[i])));
    // Within each run of changes put the removed lines first, as diff -u and git do.
    let (mut ordered, mut held): (Vec<Edit>, Vec<Edit>) = (Vec::new(), Vec::new());
    for edit in script.into_iter().rev() {
        match edit.0 {
            '+' => held.push(edit),
            '-' => ordered.push(edit),
            _ => {
                ordered.append(&mut held);
                ordered.push(edit);
            }
        }
    }
    ordered.append(&mut held);
    ordered
}

fn render_hunks(script: &[Edit]) -> String {
    // Group the changes with CONTEXT lines around each; groups that overlap or touch become one hunk.
    let mut spans: Vec<(usize, usize)> = Vec::new();
    for (i, edit) in script.iter().enumerate() {
        if edit.0 == ' ' {
            continue;
        }
        match spans.last_mut() {
            Some(last) if i.saturating_sub(CONTEXT) <= last.1 => last.1 = script.len().min(i + CONTEXT + 1),
            _ => spans.push((i.saturating_sub(CONTEXT), script.len().min(i + CONTEXT + 1))),
        }
    }
    let (mut old_at, mut new_at) = (vec![0], vec![0]); // old and new line counts before each script entry
    for edit in script {
        old_at.push(old_at[old_at.len() - 1] + usize::from(edit.0 != '+'));
        new_at.push(new_at[new_at.len() - 1] + usize::from(edit.0 != '-'));
    }
    let mut out = String::new();
    for (start, end) in spans {
        out += &format!("@@ -{} +{} @@\n", span(old_at[start], old_at[end]), span(new_at[start], new_at[end]));
        for (tag, line) in &script[start..end] {
            out += &format!("{tag}{line}");
            if !line.ends_with('\n') {
                out += &format!("\n{NO_NEWLINE}");
            }
        }
    }
    out
}

fn span(start: usize, end: usize) -> String {
    // GNU style: "5" for one line, "5,3" for three, and "4,0" (the line before) for none.
    if end - start == 1 {
        return (start + 1).to_string();
    }
    format!("{},{}", if end > start { start + 1 } else { start }, end - start)
}
