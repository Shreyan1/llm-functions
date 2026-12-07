// worktrees - give each piece of agent work its own git worktree, report what changed in it, and remove it safely.
//
//   let wt = create_worktree("/my/repo", ".worktrees", "Fix the login bug", "HEAD", false, "git", 30)?;
//   let report = worktree_changes(wt["path"].as_str().unwrap_or(""), "main", "git", 30, 50)?;  // {text, files, ...}
//   let out = remove_worktree("/my/repo", wt["path"].as_str().unwrap_or(""), false, "git", 30)?;  // {removed, text}
//
// Runs git as a subprocess, never through a shell, with a timeout and capped output. Returns Err(String).
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};
use std::io::{self, Read};
use std::path::Path;
use std::process::{Command, Stdio};
use std::thread;
use std::time::Duration;

const BRANCH_PREFIX: &str = "worktree-";
const MAX_NAME: usize = 40; // characters in a generated folder name
const MAX_OUTPUT: u64 = 1000000; // bytes kept from one git command; more is an error, not a silent cut
const NO_GIT: &str = "Install git, or pass the path to it.";
type Reader = thread::JoinHandle<io::Result<Vec<u8>>>;
type Found = (String, String);

pub fn create_worktree(
    repo: &str, root: &str, name: &str, base: &str, allow_dirty: bool, git: &str, timeout: u64,
) -> Result<Value, String> {
    let f = "create_worktree";
    // 1. Check the arguments, find the repository, and make a safe name: letters, digits, single hyphens.
    let top = open_repo(f, git, repo, base, timeout)?;
    let slug = safe_name(name);
    if slug.is_empty() {
        return Err(format!("{f}: the name needs at least one letter or digit, such as \"fix-login\"."));
    }
    if root.trim_matches('/').is_empty() {
        return Err(format!("{f}: root must name a folder, such as \".worktrees\"."));
    }

    // 2. Find the commit to start from.
    let commit = resolve(f, git, &top, base, timeout)?;

    // 3. Refuse a dirty checkout: the worktree starts from a commit, so uncommitted edits would be missing.
    if !allow_dirty {
        let dirty = status_entries(f, git, &top, timeout, &["--untracked-files=no"])?;
        if let Some(first) = dirty.first() {
            return Err(format!(
                "{f}: {top} has uncommitted changes ({}, such as {}), which the new worktree would not have. \
                 Commit or stash them, or pass allow_dirty to start from the last commit.",
                plural(dirty.len(), "file"), first.get(3..).unwrap_or("")
            ));
        }
    }

    // 4. Refuse a branch or folder that already exists, rather than reuse other work.
    let branch = format!("{BRANCH_PREFIX}{slug}");
    let reference = format!("refs/heads/{branch}");
    let (code, _, _) = run_git(f, git, &top, &["show-ref", "--verify", "--quiet", &reference], timeout)?;
    if code == 0 {
        let advice = "Pick another name, or remove the old worktree first.";
        return Err(format!("{f}: branch {branch} already exists. {advice}"));
    }
    let root = root.trim_end_matches('/');
    let folder = if Path::new(root).is_absolute() { root.to_string() } else { format!("{top}/{root}") };
    let path = format!("{folder}/{slug}");
    if Path::new(&path).symlink_metadata().is_ok() {
        return Err(format!("{f}: {path} already exists. Pick another name or root."));
    }

    // 5. Create it: a new branch at the base commit, checked out in its own folder.
    git_ok(f, git, &top, &["worktree", "add", "--quiet", "-b", &branch, &path, &commit], timeout)?;
    let path = std::fs::canonicalize(&path).map_err(|e| format!("{f}: {e}"))?;
    Ok(json!({"path": path.to_string_lossy(), "branch": branch, "base": commit}))
}

pub fn worktree_changes(path: &str, base: &str, git: &str, timeout: u64, max_files: usize) -> Result<Value, String> {
    let f = "worktree_changes";
    if max_files < 1 {
        return Err(format!("{f}: max_files must be at least 1."));
    }
    // 1. Find the worktree, its branch and the base commit.
    let top = open_repo(f, git, path, base, timeout)?;
    let branch = git_ok(f, git, &top, &["branch", "--show-current"], timeout)?.trim().to_string();
    let commit = resolve(f, git, &top, base, timeout)?;

    // 2. Count new commits, and list every file that differs from the base: committed, staged or not.
    let range = format!("{commit}..HEAD");
    let commits = count(f, &git_ok(f, git, &top, &["rev-list", "--count", &range], timeout)?)?;
    let out = git_ok(f, git, &top, &["diff", "--name-status", "--no-renames", "-z", &commit], timeout)?;
    let fields: Vec<&str> = out.split('\0').collect();
    let mut files: Vec<Value> = fields.chunks_exact(2).map(|p| json!({"status": p[0], "path": p[1]})).collect();
    let stat = git_ok(f, git, &top, &["diff", "--shortstat", &commit], timeout)?.trim().to_string();

    // 3. Add untracked files, which git diff does not show. A new folder counts as one entry.
    let status = status_entries(f, git, &top, timeout, &[])?;
    let untracked = status.iter().filter(|e| e.starts_with("??"));
    files.extend(untracked.map(|e| json!({"status": "?", "path": e.get(3..).unwrap_or("")})));

    // 4. Write the short report, listing at most max_files files.
    let head = if branch.is_empty() { "Detached HEAD".to_string() } else { format!("Branch {branch}") };
    let state = if status.is_empty() { "nothing uncommitted" } else { "with uncommitted changes" };
    let short = commit.get(..12).unwrap_or(&commit);
    let mut lines = vec![format!("{head}: {} since {short}, {state}.", plural(commits, "commit"))];
    lines.push(if stat.is_empty() { "No tracked file changed.".to_string() } else { stat.clone() });
    let total = files.len();
    files.truncate(max_files);
    for file in &files {
        lines.push(format!("{} {}", file["status"].as_str().unwrap_or(""), file["path"].as_str().unwrap_or("")));
    }
    if total > max_files {
        lines.push(format!("[... {} more not listed]", total - max_files));
    }
    Ok(json!({"branch": branch, "commits": commits, "files": files, "files_total": total, "diff_stat": stat,
              "uncommitted": !status.is_empty(), "text": lines.join("\n")}))
}

pub fn remove_worktree(repo: &str, path: &str, force: bool, git: &str, timeout: u64) -> Result<Value, String> {
    let f = "remove_worktree";
    // 1. Find the worktree in the repository's list. The main checkout is never removed.
    let top = open_repo(f, git, repo, "HEAD", timeout)?;
    if !Path::new(path).is_dir() {
        return Err(format!("{f}: {path} is not a folder. If it was deleted by hand, run git worktree prune."));
    }
    let target = std::fs::canonicalize(path).map_err(|e| format!("{f}: {e}"))?.to_string_lossy().into_owned();
    let (head, branch) = find_worktree(f, git, &top, path, &target, timeout)?;

    // 2. Look for work that removing it would lose: uncommitted files, and commits no other branch has.
    let dirty = status_entries(f, git, &target, timeout, &[])?;
    let exclude = format!("--exclude={branch}");
    let mut args = vec!["rev-list", "--count", &head, "--not", &exclude, "--branches", "--remotes"];
    if branch.is_empty() {
        args.remove(4);
    }
    let unmerged = count(f, &git_ok(f, git, &top, &args, timeout)?)?;
    let mut lost: Vec<String> = Vec::new();
    if let Some(first) = dirty.first() {
        lost.push(format!("{} (such as {})", plural(dirty.len(), "uncommitted file"), first.get(3..).unwrap_or("")));
    }
    if unmerged > 0 {
        lost.push(format!("{} that no other branch has", plural(unmerged, "commit")));
    }

    // 3. Refuse unless forced, and say why.
    if !lost.is_empty() && !force {
        let text = format!("Not removed: {path} has {}. Commit and merge that work, or call again with force to \
                            delete it.", lost.join(" and "));
        return Ok(json!({"removed": false, "text": text}));
    }

    // 4. Remove the folder, then its branch. -D, because step 2 already did git's own merged check, and wider.
    let flag = if force { "--force" } else { "--" };
    git_ok(f, git, &top, &["worktree", "remove", flag, &target], timeout)?;
    let mut text = format!("Removed {path}");
    if !branch.is_empty() {
        git_ok(f, git, &top, &["branch", "-D", &branch], timeout)?;
        text += &format!(" and branch {branch}");
    }
    if !lost.is_empty() {
        text += &format!(", deleting {}", lost.join(" and "));
    }
    if unmerged > 0 {
        text += &format!(". Its last commit was {}", head.get(..12).unwrap_or(&head)); // how to find the work again
    }
    Ok(json!({"removed": true, "text": text + "."}))
}

fn find_worktree(f: &str, git: &str, top: &str, path: &str, target: &str, timeout: u64) -> Result<Found, String> {
    // The linked worktree at target, from the repository's own list: (HEAD commit, branch or "").
    let listing = git_ok(f, git, top, &["worktree", "list", "--porcelain", "-z"], timeout)?;
    for (i, record) in listing.split("\0\0").enumerate() {
        let fields: Vec<&str> = record.split('\0').collect();
        if fields[0] != format!("worktree {target}") {
            continue;
        }
        if i == 0 {
            return Err(format!("{f}: {path} is the main checkout, not a worktree you can remove."));
        }
        let head = fields.iter().find_map(|x| x.strip_prefix("HEAD ")).unwrap_or("");
        let branch = fields.iter().find_map(|x| x.strip_prefix("branch refs/heads/")).unwrap_or("");
        return Ok((head.to_string(), branch.to_string()));
    }
    Err(format!("{f}: {path} is not a worktree of {top}."))
}

fn open_repo(f: &str, git: &str, folder: &str, reference: &str, timeout: u64) -> Result<String, String> {
    // The repository's top folder, after the checks every function shares.
    if timeout < 1 {
        return Err(format!("{f}: timeout must be a whole number of seconds, at least 1."));
    }
    if !Path::new(folder).is_dir() {
        return Err(format!("{f}: {folder} is not a folder."));
    }
    if reference.trim().is_empty() || reference.starts_with('-') {
        return Err(format!("{f}: \"{reference}\" is not a valid base.")); // "-x" would be read as an option
    }
    let (code, out, _) = run_git(f, git, folder, &["rev-parse", "--show-toplevel"], timeout)?;
    if code != 0 {
        return Err(format!("{f}: {folder} is not inside a git repository."));
    }
    Ok(out.trim().to_string())
}

fn safe_name(name: &str) -> String {
    // ASCII letters and digits kept (lower-cased), every other run of characters made one hyphen.
    let mut out = String::new();
    for ch in name.chars().map(|c| c.to_ascii_lowercase()) {
        if out.len() > MAX_NAME {
            break; // a model may send a whole paragraph as the name
        }
        if ch.is_ascii_lowercase() || ch.is_ascii_digit() {
            out.push(ch);
        } else if !out.is_empty() && !out.ends_with('-') {
            out.push('-');
        }
    }
    out.chars().take(MAX_NAME).collect::<String>().trim_matches('-').to_string()
}

fn plural(n: usize, word: &str) -> String {
    format!("{n} {word}{}", if n == 1 { "" } else { "s" })
}

fn count(f: &str, text: &str) -> Result<usize, String> {
    text.trim().parse().map_err(|_| format!("{f}: git rev-list did not print a count."))
}

fn resolve(f: &str, git: &str, top: &str, base: &str, timeout: u64) -> Result<String, String> {
    let wanted = format!("{base}^{{commit}}");
    let (code, out, _) = run_git(f, git, top, &["rev-parse", "--verify", "--quiet", &wanted], timeout)?;
    if code != 0 {
        let advice = "A new repository needs one commit first.";
        return Err(format!("{f}: \"{base}\" does not name a commit in {top}. {advice}"));
    }
    Ok(out.trim().to_string())
}

fn status_entries(f: &str, git: &str, folder: &str, timeout: u64, extra: &[&str]) -> Result<Vec<String>, String> {
    // One "XY path" entry per changed file, untracked included unless extra says otherwise.
    let mut args = vec!["status", "--porcelain", "-z", "--no-renames"];
    args.extend(extra);
    let out = git_ok(f, git, folder, &args, timeout)?;
    Ok(out.split('\0').filter(|e| !e.is_empty()).map(String::from).collect())
}

fn git_ok(f: &str, git: &str, cwd: &str, args: &[&str], timeout: u64) -> Result<String, String> {
    let (code, out, err) = run_git(f, git, cwd, args, timeout)?;
    if code != 0 {
        let err: String = err.trim().chars().take(300).collect();
        return Err(format!("{f}: git {} failed: {err}", args[0]));
    }
    Ok(out)
}

fn run_git(f: &str, git: &str, cwd: &str, args: &[&str], timeout: u64) -> Result<(i32, String, String), String> {
    // (exit code, stdout, stderr). No shell, no input, a time limit, and at most MAX_OUTPUT bytes kept.
    let spawned = Command::new(git).args(args).current_dir(cwd).stdin(Stdio::null()).stdout(Stdio::piped())
        .stderr(Stdio::piped()).spawn();
    let mut child = spawned.map_err(|e| match e.kind() {
        io::ErrorKind::NotFound => format!("{f}: git was not found (tried {git}). {NO_GIT}"),
        _ => format!("{f}: could not run {git}. Check that it is a program you may run."),
    })?;
    let out = read_capped(child.stdout.take());
    let err = read_capped(child.stderr.take());
    let mut status = None;
    for _ in 0..timeout * 100 {
        status = child.try_wait().map_err(|e| format!("{f}: {e}"))?;
        if status.is_some() {
            break;
        }
        thread::sleep(Duration::from_millis(10));
    }
    let Some(status) = status else {
        child.kill().map_err(|e| format!("{f}: {e}"))?;
        child.wait().map_err(|e| format!("{f}: {e}"))?;
        let what = format!("git {} did not finish within the {timeout}-second timeout", args[0]);
        return Err(format!("{f}: {what}, so it was stopped."));
    };
    let joined = |reader: Reader| {
        reader.join().map_err(|_| format!("{f}: a reader stopped"))?.map_err(|e| format!("{f}: {e}"))
    };
    let (out, err) = (joined(out)?, joined(err)?);
    if out.len() as u64 > MAX_OUTPUT {
        return Err(format!("{f}: git {} printed more than {MAX_OUTPUT} bytes.", args[0]));
    }
    let text = |bytes: &[u8]| String::from_utf8_lossy(bytes).into_owned();
    Ok((status.code().unwrap_or(-1), text(&out), text(&err)))
}

fn read_capped<R: Read + Send + 'static>(pipe: Option<R>) -> Reader {
    // Keep the first MAX_OUTPUT + 1 bytes and drain the rest, so git never blocks on a full pipe.
    thread::spawn(move || {
        let mut kept = Vec::new();
        if let Some(mut pipe) = pipe {
            (&mut pipe).take(MAX_OUTPUT + 1).read_to_end(&mut kept)?;
            io::copy(&mut pipe, &mut io::sink())?;
        }
        Ok(kept)
    })
}
