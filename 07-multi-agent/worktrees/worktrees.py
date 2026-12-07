# worktrees - give each piece of agent work its own git worktree, report what changed in it, and remove it safely.
#
#   wt = create_worktree("/my/repo", ".worktrees", "Fix the login bug")  # {"path", "branch", "base"}
#   report = worktree_changes(wt["path"], wt["base"])                    # {"text", "files", "uncommitted", ...}
#   out = remove_worktree("/my/repo", wt["path"])                        # {"removed": False, "text": "Not removed..."}
#
# Runs git as a subprocess, never through a shell, with a timeout and capped output. Raises WorktreeError.
# Independent reference code. Not the source of any product.

import os
import subprocess
import threading

BRANCH_PREFIX = "worktree-"
MAX_NAME = 40  # characters in a generated folder name
MAX_OUTPUT = 1000000  # bytes kept from one git command; more is an error, not a silent cut
CHUNK = 65536
NO_GIT = "Install git, or pass the path to it."


class WorktreeError(Exception):
    pass


def create_worktree(repo, root, name, base="HEAD", allow_dirty=False, git="git", timeout=30):
    fn = "create_worktree"
    # 1. Check the arguments, find the repository, and make a safe name: letters, digits, single hyphens.
    top = open_repo(fn, git, repo, base, timeout)
    slug = safe_name(name)
    if not slug:
        raise WorktreeError(fn + ': the name needs at least one letter or digit, such as "fix-login".')
    if not isinstance(root, str) or not root.strip("/"):
        raise WorktreeError(fn + ": root must name a folder, such as \".worktrees\".")

    # 2. Find the commit to start from.
    commit = resolve(fn, git, top, base, timeout)

    # 3. Refuse a dirty checkout: the worktree starts from a commit, so uncommitted edits would be missing.
    if not allow_dirty:
        dirty = status_entries(fn, git, top, timeout, ["--untracked-files=no"])
        if dirty:
            raise WorktreeError("%s: %s has uncommitted changes (%s, such as %s), which the new worktree would "
                                "not have. Commit or stash them, or pass allow_dirty to start from the last commit."
                                % (fn, top, plural(len(dirty), "file"), dirty[0][3:]))

    # 4. Refuse a branch or folder that already exists, rather than reuse other work.
    branch = BRANCH_PREFIX + slug
    code, _, _ = run_git(fn, git, top, ["show-ref", "--verify", "--quiet", "refs/heads/" + branch], timeout)
    if code == 0:
        raise WorktreeError("%s: branch %s already exists. Pick another name, or remove the old worktree first."
                            % (fn, branch))
    folder = root.rstrip("/") if os.path.isabs(root) else top + "/" + root.rstrip("/")
    path = folder + "/" + slug
    if os.path.lexists(path):
        raise WorktreeError("%s: %s already exists. Pick another name or root." % (fn, path))

    # 5. Create it: a new branch at the base commit, checked out in its own folder.
    git_ok(fn, git, top, ["worktree", "add", "--quiet", "-b", branch, path, commit], timeout)
    return {"path": os.path.realpath(path), "branch": branch, "base": commit}


def worktree_changes(path, base, git="git", timeout=30, max_files=50):
    fn = "worktree_changes"
    if type(max_files) is not int or max_files < 1:
        raise WorktreeError(fn + ": max_files must be at least 1.")
    # 1. Find the worktree, its branch and the base commit.
    top = open_repo(fn, git, path, base, timeout)
    branch = git_ok(fn, git, top, ["branch", "--show-current"], timeout).strip()
    commit = resolve(fn, git, top, base, timeout)

    # 2. Count new commits, and list every file that differs from the base: committed, staged or not.
    commits = count(fn, git_ok(fn, git, top, ["rev-list", "--count", commit + "..HEAD"], timeout))
    fields = git_ok(fn, git, top, ["diff", "--name-status", "--no-renames", "-z", commit], timeout).split("\0")
    files = [{"status": fields[i], "path": fields[i + 1]} for i in range(0, len(fields) - 1, 2)]
    stat = git_ok(fn, git, top, ["diff", "--shortstat", commit], timeout).strip()

    # 3. Add untracked files, which git diff does not show. A new folder counts as one entry.
    status = status_entries(fn, git, top, timeout, [])
    files += [{"status": "?", "path": e[3:]} for e in status if e.startswith("??")]

    # 4. Write the short report, listing at most max_files files.
    head = ("Branch " + branch) if branch else "Detached HEAD"
    lines = ["%s: %s since %s, %s." % (head, plural(commits, "commit"), commit[:12],
                                       "with uncommitted changes" if status else "nothing uncommitted"),
             stat or "No tracked file changed."]
    lines += [f["status"] + " " + f["path"] for f in files[:max_files]]
    if len(files) > max_files:
        lines.append("[... %d more not listed]" % (len(files) - max_files))
    return {"branch": branch, "commits": commits, "files": files[:max_files], "files_total": len(files),
            "diff_stat": stat, "uncommitted": bool(status), "text": "\n".join(lines)}


def remove_worktree(repo, path, force=False, git="git", timeout=30):
    fn = "remove_worktree"
    # 1. Find the worktree in the repository's list. The main checkout is never removed.
    top = open_repo(fn, git, repo, "HEAD", timeout)
    if not os.path.isdir(path):
        raise WorktreeError("%s: %s is not a folder. If it was deleted by hand, run git worktree prune." % (fn, path))
    target = os.path.realpath(path)
    head, branch = find_worktree(fn, git, top, path, target, timeout)

    # 2. Look for work that removing it would lose: uncommitted files, and commits no other branch has.
    dirty = status_entries(fn, git, target, timeout, [])
    others = ["--not"] + (["--exclude=" + branch] if branch else []) + ["--branches", "--remotes"]
    unmerged = count(fn, git_ok(fn, git, top, ["rev-list", "--count", head] + others, timeout))
    lost = []
    if dirty:
        lost.append("%s (such as %s)" % (plural(len(dirty), "uncommitted file"), dirty[0][3:]))
    if unmerged:
        lost.append(plural(unmerged, "commit") + " that no other branch has")

    # 3. Refuse unless forced, and say why.
    if lost and not force:
        return {"removed": False, "text": "Not removed: %s has %s. Commit and merge that work, or call again "
                                          "with force to delete it." % (path, " and ".join(lost))}

    # 4. Remove the folder, then its branch. -D, because step 2 already did git's own merged check, and wider.
    git_ok(fn, git, top, ["worktree", "remove", "--force" if force else "--", target], timeout)
    text = "Removed " + path
    if branch:
        git_ok(fn, git, top, ["branch", "-D", branch], timeout)
        text += " and branch " + branch
    if lost:
        text += ", deleting " + " and ".join(lost)
    if unmerged:  # the commit id is how to find the work again while git still keeps it
        text += ". Its last commit was " + head[:12]
    return {"removed": True, "text": text + "."}


def find_worktree(fn, git, top, path, target, timeout):
    # The linked worktree at target, from the repository's own list: (HEAD commit, branch or "").
    records = git_ok(fn, git, top, ["worktree", "list", "--porcelain", "-z"], timeout).split("\0\0")
    for i, record in enumerate(records):
        fields = record.split("\0")
        if fields[0] != "worktree " + target:
            continue
        if i == 0:
            raise WorktreeError("%s: %s is the main checkout, not a worktree you can remove." % (fn, path))
        head = next((f[5:] for f in fields if f.startswith("HEAD ")), "")
        return head, next((f[18:] for f in fields if f.startswith("branch refs/heads/")), "")
    raise WorktreeError("%s: %s is not a worktree of %s." % (fn, path, top))


def open_repo(fn, git, folder, ref, timeout):
    # The repository's top folder, after the checks every function shares.
    if type(timeout) is not int or timeout < 1:
        raise WorktreeError(fn + ": timeout must be a whole number of seconds, at least 1.")
    if not isinstance(folder, str) or not os.path.isdir(folder):
        raise WorktreeError("%s: %s is not a folder." % (fn, folder))
    if not isinstance(ref, str) or not ref.strip() or ref.startswith("-"):  # "-x" would be read as an option
        raise WorktreeError('%s: "%s" is not a valid base.' % (fn, ref))
    code, out, _ = run_git(fn, git, folder, ["rev-parse", "--show-toplevel"], timeout)
    if code != 0:
        raise WorktreeError("%s: %s is not inside a git repository." % (fn, folder))
    return out.strip()


def safe_name(name):
    # ASCII letters and digits kept (lower-cased), every other run of characters made one hyphen.
    if not isinstance(name, str):
        return ""
    out = ""
    for ch in name:
        if len(out) > MAX_NAME:  # a model may send a whole paragraph as the name
            break
        if ("a" <= ch <= "z") or ("0" <= ch <= "9"):
            out += ch
        elif "A" <= ch <= "Z":
            out += ch.lower()
        elif out and out[-1] != "-":
            out += "-"
    return out[:MAX_NAME].strip("-")


def plural(n, word):
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def count(fn, text):
    if not (text.strip().isascii() and text.strip().isdigit()):
        raise WorktreeError(fn + ": git rev-list did not print a count.")
    return int(text)


def resolve(fn, git, top, base, timeout):
    code, out, _ = run_git(fn, git, top, ["rev-parse", "--verify", "--quiet", base + "^{commit}"], timeout)
    if code != 0:
        raise WorktreeError('%s: "%s" does not name a commit in %s. A new repository needs one commit first.'
                            % (fn, base, top))
    return out.strip()


def status_entries(fn, git, folder, timeout, extra):
    # One "XY path" entry per changed file, untracked included unless extra says otherwise.
    out = git_ok(fn, git, folder, ["status", "--porcelain", "-z", "--no-renames"] + extra, timeout)
    return [e for e in out.split("\0") if e]


def git_ok(fn, git, cwd, args, timeout):
    code, out, err = run_git(fn, git, cwd, args, timeout)
    if code != 0:
        raise WorktreeError("%s: git %s failed: %s" % (fn, args[0], err.strip()[:300]))
    return out


def run_git(fn, git, cwd, args, timeout):
    # (exit code, stdout, stderr). No shell, no input, a time limit, and at most MAX_OUTPUT bytes kept.
    try:
        proc = subprocess.Popen([git] + args, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE)
    except FileNotFoundError:
        raise WorktreeError("%s: git was not found (tried %s). %s" % (fn, git, NO_GIT)) from None
    except OSError:
        raise WorktreeError("%s: could not run %s. Check that it is a program you may run." % (fn, git)) from None
    kept = (bytearray(), bytearray())
    readers = [threading.Thread(target=read_capped, args=(pipe, out), daemon=True)
               for pipe, out in ((proc.stdout, kept[0]), (proc.stderr, kept[1]))]
    for reader in readers:
        reader.start()
    try:
        proc.wait(timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        raise WorktreeError("%s: git %s did not finish within the %d-second timeout, so it was stopped."
                            % (fn, args[0], timeout)) from None
    for reader in readers:
        reader.join()
    if len(kept[0]) > MAX_OUTPUT:
        raise WorktreeError("%s: git %s printed more than %d bytes." % (fn, args[0], MAX_OUTPUT))
    return proc.returncode, kept[0].decode("utf-8", "replace"), kept[1].decode("utf-8", "replace")


def read_capped(pipe, out):
    # Keep the first MAX_OUTPUT + 1 bytes and drain the rest, so git never blocks on a full pipe.
    size = 1
    while size > 0:  # ends at end of file, which comes when git exits or is stopped
        chunk = os.read(pipe.fileno(), CHUNK)
        size = len(chunk)
        out += chunk[:MAX_OUTPUT + 1 - len(out)]
    pipe.close()
