# Test driver: reads a scenario input on stdin, runs its steps against a real git repository, prints the results.
#
# Input: {"repo": {path: content} or absent, "steps": [...]}. Everything lives in ./case, removed at the end.
# "repo" files are committed as the first commit of case/repo, on branch main. Steps, in order:
#   {"op": "create" | "changes" | "remove", ...arguments}   call the function; record {"result"} or {"error"}
#   {"op": "write", "path", "content"}                     write a file (the "agent's work")
#   {"op": "script", "path", "content"}                    write an executable file (a fake git)
#   {"op": "git", "cwd", "args"}                           run git for setup; a failure stops the case
#   {"op": "list", "cwd"}                                  record the repository's worktrees and branches

import copy
import json
import os
import pathlib
import shutil
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent)]

from worktrees import create_worktree, remove_worktree, worktree_changes  # noqa: E402

# Fixed names and dates make commit ids the same on every run; no user or system git config is read.
os.environ.update({"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "LC_ALL": "C",
                   "GIT_CEILING_DIRECTORIES": os.getcwd(), "GIT_AUTHOR_NAME": "Test",
                   "GIT_AUTHOR_EMAIL": "test@example.com", "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z",
                   "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.com",
                   "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z"})


def git(cwd, args):
    proc = subprocess.run(["git"] + args, cwd=cwd, capture_output=True, text=True, timeout=30)
    if proc.returncode != 0:
        raise RuntimeError("driver: git %s failed: %s" % (" ".join(args), proc.stderr.strip()))
    return proc.stdout


def write(path, content, mode):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    pathlib.Path(path).write_bytes(content.encode("utf-8"))
    os.chmod(path, mode)


def call(step):
    a = step
    if a["op"] == "create":
        return create_worktree(a["repo"], a["root"], a["name"], base=a.get("base", "HEAD"),
                               allow_dirty=a.get("allow_dirty", False), git=a.get("git", "git"),
                               timeout=a.get("timeout", 30))
    if a["op"] == "changes":
        return worktree_changes(a["path"], a["base"], git=a.get("git", "git"), timeout=a.get("timeout", 30),
                                max_files=a.get("max_files", 50))
    return remove_worktree(a["repo"], a["path"], force=a.get("force", False), git=a.get("git", "git"),
                           timeout=a.get("timeout", 30))


def run(args):
    if "repo" in args:
        for name, content in args["repo"].items():
            write("case/repo/" + name, content, 0o644)
        git("case/repo", ["init", "-q", "-b", "main"])
        git("case/repo", ["add", "-A"])
        git("case/repo", ["commit", "-q", "-m", "first"])
    steps = []
    for step in args["steps"]:
        if step["op"] in ("write", "script"):
            write(step["path"], step["content"], 0o755 if step["op"] == "script" else 0o644)
        elif step["op"] == "git":
            git(step["cwd"], step["args"])
        elif step["op"] == "list":
            trees = [line[9:] for line in git(step["cwd"], ["worktree", "list", "--porcelain"]).splitlines()
                     if line.startswith("worktree ")]
            steps.append({"worktrees": trees,
                          "branches": git(step["cwd"], ["branch", "--format=%(refname:short)"]).split()})
        else:
            try:
                steps.append({"result": call(step)})
            except Exception as e:
                steps.append({"error": str(e)})
    return {"steps": steps}


args = json.load(sys.stdin)
os.mkdir("case")  # fails, so nothing is removed, if a case folder is already there
before = copy.deepcopy(args)
try:
    out = {"result": run(args)}
    if args != before:
        out = {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
finally:
    shutil.rmtree("case", ignore_errors=True)
json.dump(out, sys.stdout, ensure_ascii=False)
