# worktrees

`worktrees` gives each piece of agent work its own git worktree on a new branch, reports what changed, and removes it without losing work.

Known as: `--worktree` and `isolation: worktree` (Claude Code), worktrees (Codex app, Gemini CLI), `git worktree`, worktree isolation.

## What it does

A *git worktree* is a second working folder of one repository, with its own files and branch but a shared history. With one per helper, ==no helper can overwrite another's files==. Three functions cover the life of one worktree:

- `create_worktree(repo, root, name)` makes a folder under `root`, named safely from `name`, on a new branch `worktree-<name>` that starts at `base` (the current commit by default).
- `worktree_changes(path, base)` reports commits since the base, changed files, a diff stat and whether anything is uncommitted, as data and as a short text.
- `remove_worktree(repo, path)` deletes the folder and its branch, but refuses while that would lose work, unless the caller passes `force`.

```python
create_worktree("/src/app", ".worktrees", "Fix the login bug")
  -> {"path": "/src/app/.worktrees/fix-the-login-bug", "branch": "worktree-fix-the-login-bug", "base": "089ae92f..."}
remove_worktree("/src/app", "/src/app/.worktrees/fix-the-login-bug")
  -> {"removed": false, "text": "Not removed: ... has 1 commit that no other branch has. ..."}
```

## The problem

Helpers running in parallel, as `07-multi-agent/subagent` allows, clash when they share one checkout:

- **Edits collide:** Two helpers that change the same file overwrite each other, and neither notices.
- **Nobody can tell whose change is whose:** The parent sees one pile of edits and cannot keep or discard one helper's work alone.
- **Clean-up destroys work:** Deleting a finished helper's folder with `rm -rf` or `git worktree remove --force` also deletes commits and files nobody has merged.

## Flowchart

Creating a worktree has one path and several early errors, all before anything is written.

```flowchart
start: CREATE-WORKTREE(repo, root, name, base)
if: Not a repository, or a bad argument? | yes: end: Error
step: Make a safe folder and branch name
step: Find the commit that base names
if: Uncommitted edits in the checkout? | yes: end: Error, unless allow_dirty
if: Branch or folder already there? | yes: end: Error
step: git worktree add on a new branch
end: Return path, branch and base commit
```

Removing one turns on a single decision.

```flowchart
start: REMOVE-WORKTREE(repo, path, force)
if: Not a linked worktree of repo? | yes: end: Error
step: Look for uncommitted and untracked files
step: Count commits that no other branch has
if: Work would be lost, and not forced? | yes: end: Return "Not removed" and why
step: git worktree remove
step: Delete its branch
end: Return what was removed and deleted
```

## Algorithm

The life of a worktree in words. Steps 1 to 3 create it, step 4 reports on it, and steps 5 to 7 remove it.

1. **Name it:** Check the arguments, find the repository, and turn `name` into a safe folder and branch name of at most 40 characters. {lines 1-3}
2. **Check the start:** Find the commit `base` names. Refuse if the main checkout has uncommitted edits to tracked files, because the worktree starts from a commit and would silently lack them. {lines 4-5}
3. **Create it:** Refuse a branch or folder that already exists, since either may hold someone's work, then run `git worktree add` on a new branch. {lines 6-11}
4. **Report:** Count commits since the base, list files that differ from it (committed, staged or not), add untracked files, and write a text listing at most `max_files` of them. {lines 12-19}
5. **Find it:** Look the path up in the repository's own worktree list. A path that is not listed, or is the main checkout, is an error. {lines 20-22}
6. **Look for work:** Collect uncommitted and untracked files, and count commits that no other local or remote branch has. If there are any and `force` is not set, say what would be lost and stop. {lines 23-26}
7. **Remove it:** Run `git worktree remove`, delete the branch, and say what was deleted, with the last commit id if commits were lost. {lines 27-29}

## Pseudocode

The exact version, as three procedures numbered in one sequence. The rest of the page refers to these line numbers.

```pseudocode
CREATE-WORKTREE(repo, root, name, base, allow_dirty)
 1  top ← OPEN-REPO(repo, base)               ▷ checks arguments, finds the repository
 2  slug ← SAFE-NAME(name)                    ▷ a-z, 0-9, single hyphens, at most 40
 3  if slug is empty or root is empty then error
 4  commit ← the commit that base names in top, or error
 5  if not allow_dirty and top has changed tracked files then error
 6  branch ← "worktree-" + slug
 7  if branch exists then error
 8  path ← root + "/" + slug                  ▷ root is under top unless absolute
 9  if path exists then error
10  git worktree add -b branch path commit
11  return real path, branch, commit
WORKTREE-CHANGES(path, base, max_files)
12  top ← OPEN-REPO(path, base); commit ← the commit that base names
13  n ← number of commits in commit..HEAD
14  files ← git diff --name-status commit     ▷ committed, staged and unstaged
15  stat ← git diff --shortstat commit
16  status ← git status --porcelain           ▷ untracked files included
17  files ← files + each untracked entry of status, marked "?"
18  text ← branch, n, whether status is empty, stat, the first max_files files
19  return files[0..max_files), length(files), stat, status is not empty, text
REMOVE-WORKTREE(repo, path, force)
20  top ← OPEN-REPO(repo, "HEAD")
21  entry ← the entry for path in git worktree list, or error
22  if entry is the first in the list then error     ▷ the main checkout
23  dirty ← git status --porcelain in path
24  extra ← commits from entry.head that no other local or remote branch has
25  if (dirty is not empty or extra > 0) and not force then
26      return not removed, with what would be lost
27  git worktree remove [--force] path
28  if entry is on a branch then git branch -D entry.branch
29  return removed, with what was deleted and, if extra > 0, the last commit id
```

Every git command goes through one helper, `RUN-GIT`, which passes arguments as a list with no shell, gives git no input, stops it after `timeout` seconds and keeps at most 1,000,000 bytes of output. More is an error, because a cut file list would hide files.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **A new branch, or a detached HEAD?** A new branch, `worktree-<name>`, so the parent can review, merge or push the work by name. `remove_worktree` deletes it again.
- **What about uncommitted edits in the main checkout?** An error unless the caller passes `allow_dirty`. Copying them means applying a patch that can fail half-way.
- **What counts as work that would be lost?** Uncommitted and untracked files, and commits no other local or remote branch contains (pseudocode line 24). Ignored files do not count, as in `git worktree remove`. ==Merged or pushed work is safe to remove==, but a squash merge leaves the original commits unmerged, so that needs `force`.
- **An error, or a reply, when removal is refused?** A reply with `removed: false`, because keeping the work is the safe, expected outcome and the text can go straight to a model.
- **Why no shell?** Names and paths may come from a model. As list arguments, `x; rm -rf ~` is only text, and a base starting with `-` is refused.
- **Where do worktrees go?** Under the caller's folder, relative to the repository unless absolute. Inside the repository it shows up as untracked, which is why the dirty check counts only tracked files. Add it to `.gitignore`.
- **What is left out?** Copying ignored files such as `.env`, locks, scheduled clean-up and merging back. Each is the caller's policy.

## Use it

Create a worktree for each helper, give the helper tools that work in that folder, then report and clean up.

```python
from worktrees import create_worktree, worktree_changes, remove_worktree
from subagent import subagent                          # 07-multi-agent/subagent

wt = create_worktree("/my/repo", ".worktrees", "fix login bug")
tools, run_tools = my_file_tools(cwd=wt["path"])       # the helper sees only its own folder
answer = subagent('{"task": "Fix the login bug and commit."}', llm, tools, run_tools)
report = worktree_changes(wt["path"], wt["base"])
print(report["text"])                                  # branch, commits, diff stat, files
done = remove_worktree("/my/repo", wt["path"])         # refuses while work would be lost
print(done["text"])
```

## Code

The same three functions in three languages. Each file stands alone and needs git 2.36 or later, on the `PATH` or passed in as `git`.

{{code}}

## On local models

These functions call no model, but names they receive and text they return often pass through one.

- **A sentence as the name:** Punctuation, emoji and other scripts are dropped, leaving ASCII letters and digits joined by single hyphens, at most 40 characters (pseudocode line 2).
- **A report too long for a small window:** One `npm install` without a `.gitignore` entry creates thousands of files. An untracked folder is one entry, and the text lists at most `max_files` files (50 by default) with a count of the rest.
- **A model that wants to tidy up:** Removal is refused while work would be lost, and the reply says why. Keep `force` out of any tool the model can call.

## How it was tested

The scripted cases run real git on temporary repositories, so git must be installed. Fixed author dates keep commit ids stable, and small scripts stand in for a git that hangs or prints too much.

{{verified}}

## In real tools

Four tools that use worktrees for the same purpose. Nothing here is copied from them.

- **Claude Code:** Documented as `--worktree <name>` making `.claude/worktrees/<name>/` on a branch `worktree-<name>`, from the remote default branch unless `worktree.baseRef` is `"head"`. A subagent with `isolation: worktree` gets its own, removed at once if it ends with no changes or new commits. [Worktrees](https://code.claude.com/docs/en/worktrees)
- **Codex app:** Documented as starting worktrees in a detached HEAD, copying the chosen branch's uncommitted changes into them, and saving a snapshot before deleting one. [Worktrees](https://learn.chatgpt.com/docs/environments/git-worktrees)
- **Gemini CLI:** Documented as an experimental `--worktree` flag that creates `.gemini/worktrees/<name>` and never deletes a worktree itself. [Git worktrees](https://geminicli.com/docs/cli/git-worktrees)
- **opencode:** Its source documents an experimental worktree API whose delete call takes a `force` flag. [worktree.md](https://github.com/anomalyco/opencode/blob/57f28ac6fc4cb5cb61c9efb56a93cba030280d62/packages/core/src/plugin/skill/opencode/api/worktree.md)
