// Test driver: reads a scenario input, runs its steps against a real git repository, returns the results.
//
// Input: {"repo": {path: content} or absent, "steps": [...]}. Everything lives in ./case, removed at the end.
// "repo" files are committed as the first commit of case/repo, on branch main. Steps, in order:
//   {"op": "create" | "changes" | "remove", ...arguments}   call the function; record {"result"} or {"error"}
//   {"op": "write", "path", "content"}                     write a file (the "agent's work")
//   {"op": "script", "path", "content"}                    write an executable file (a fake git)
//   {"op": "git", "cwd", "args"}                           run git for setup; a failure stops the case
//   {"op": "list", "cwd"}                                  record the repository's worktrees and branches

use serde_json::{json, Value};
use std::os::unix::fs::PermissionsExt;
use std::path::Path;
use std::process::Command;

#[path = "../worktrees.rs"]
mod worktrees;

// The model: (messages, tools) -> reply. Not used: worktrees makes no model calls.
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

// Fixed names and dates make commit ids the same on every run; no user or system git config is read.
fn set_git_env() -> Result<(), String> {
    let cwd = std::env::current_dir().map_err(|e| e.to_string())?;
    let date = "2026-01-01T00:00:00Z";
    let vars = [("GIT_CONFIG_GLOBAL", "/dev/null"), ("GIT_CONFIG_NOSYSTEM", "1"), ("LC_ALL", "C"),
        ("GIT_AUTHOR_NAME", "Test"), ("GIT_AUTHOR_EMAIL", "test@example.com"), ("GIT_AUTHOR_DATE", date),
        ("GIT_COMMITTER_NAME", "Test"), ("GIT_COMMITTER_EMAIL", "test@example.com"), ("GIT_COMMITTER_DATE", date)];
    for (key, value) in vars {
        std::env::set_var(key, value);
    }
    std::env::set_var("GIT_CEILING_DIRECTORIES", cwd);
    Ok(())
}

fn git(cwd: &str, args: &[&str]) -> Result<String, String> {
    let out = Command::new("git").args(args).current_dir(cwd).output().map_err(|e| e.to_string())?;
    if !out.status.success() {
        let err = String::from_utf8_lossy(&out.stderr).trim().to_string();
        return Err(format!("driver: git {} failed: {err}", args.join(" ")));
    }
    Ok(String::from_utf8_lossy(&out.stdout).into_owned())
}

fn write_file(path: &str, content: &str, mode: u32) -> Result<(), String> {
    if let Some(parent) = Path::new(path).parent() {
        std::fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    std::fs::write(path, content).map_err(|e| e.to_string())?;
    std::fs::set_permissions(path, std::fs::Permissions::from_mode(mode)).map_err(|e| e.to_string())
}

fn call(a: &Value) -> Result<Value, String> {
    let s = |key: &str, default: &'static str| a[key].as_str().map(String::from).unwrap_or(default.to_string());
    let (git, timeout) = (s("git", "git"), a["timeout"].as_u64().unwrap_or(30));
    match a["op"].as_str().unwrap_or("") {
        "create" => worktrees::create_worktree(&s("repo", ""), &s("root", ""), &s("name", ""), &s("base", "HEAD"),
            a["allow_dirty"].as_bool().unwrap_or(false), &git, timeout),
        "changes" => worktrees::worktree_changes(&s("path", ""), &s("base", ""), &git, timeout,
            a["max_files"].as_u64().unwrap_or(50) as usize),
        _ => worktrees::remove_worktree(&s("repo", ""), &s("path", ""), a["force"].as_bool().unwrap_or(false),
            &git, timeout),
    }
}

fn run_steps(input: &Value) -> Result<Value, String> {
    if let Some(files) = input["repo"].as_object() {
        for (name, content) in files {
            write_file(&format!("case/repo/{name}"), content.as_str().unwrap_or(""), 0o644)?;
        }
        git("case/repo", &["init", "-q", "-b", "main"])?;
        git("case/repo", &["add", "-A"])?;
        git("case/repo", &["commit", "-q", "-m", "first"])?;
    }
    let mut steps = Vec::new();
    for step in input["steps"].as_array().ok_or("input.steps must be a list")? {
        let text = |key: &str| step[key].as_str().unwrap_or("").to_string();
        match step["op"].as_str().unwrap_or("") {
            "write" => write_file(&text("path"), &text("content"), 0o644)?,
            "script" => write_file(&text("path"), &text("content"), 0o755)?,
            "git" => {
                let args: Vec<&str> = step["args"].as_array().ok_or("git args must be a list")?
                    .iter().map(|v| v.as_str().unwrap_or("")).collect();
                git(&text("cwd"), &args)?;
            }
            "list" => {
                let trees: Vec<String> = git(&text("cwd"), &["worktree", "list", "--porcelain"])?.lines()
                    .filter_map(|line| line.strip_prefix("worktree ")).map(String::from).collect();
                let branches = git(&text("cwd"), &["branch", "--format=%(refname:short)"])?;
                let branches: Vec<&str> = branches.split_whitespace().collect();
                steps.push(json!({"worktrees": trees, "branches": branches}));
            }
            _ => steps.push(match call(step) {
                Ok(result) => json!({"result": result}),
                Err(error) => json!({"error": error}),
            }),
        }
    }
    Ok(json!({"steps": steps}))
}

pub fn run(input: &Value, _llm: Llm) -> Result<Value, String> {
    set_git_env()?;
    std::fs::create_dir("case").map_err(|e| e.to_string())?; // fails, so nothing is removed, if it is there
    let result = run_steps(input);
    std::fs::remove_dir_all("case").map_err(|e| e.to_string())?;
    result
}
