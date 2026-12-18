# checkpoints

`checkpoints` copies each file before an agent's edit tool first changes it, so files and conversation can be rewound to an earlier prompt.

Known as: `/rewind` (Claude Code), checkpointing (Claude Code, Gemini CLI), checkpoints (Cline, Command Code), file rewind, undo.

## What it does

`checkpoints` gives the user an undo per prompt. When a prompt arrives, `begin` opens a checkpoint for it. The agent's edit tool calls `before_write(path)` just before it changes a file, and the first time a file is touched in that checkpoint its bytes are copied into a store.

Later, `rewind` puts back ==every file the agent changed since that prompt==, and can also cut the conversation to just before it. `list_checkpoints` shows what each checkpoint holds. No model calls. For example:

```
begin p1    write a.txt "v2"     saves a.txt = "v1"
begin p2    write a.txt "v3"     saves a.txt = "v2"
            write b.txt "new"    saves "b.txt did not exist"
rewind p2   a.txt = "v2", b.txt deleted, messages = messages[0:3]
```

## The problem

An agent can go wrong across several files in one turn. It rewrites the wrong function or deletes a test. The user wants the project back as it was before that prompt, and doing that by hand is slow:

- **Finding every file:** The user has to work out which files the agent touched, and which it created.
- **Relying on git:** `git` helps only if there was a commit just before the prompt.
- **Rewinding only the conversation:** The model forgets the edits, but they are still on disk, so it is wrong about the files.

Recording each file just before the edit tool changes it makes the undo exact for every change that tool makes.

## Flowchart

The whole of `rewind` at a glance. There is one early exit, for a checkpoint id that does not exist.

```flowchart
start: REWIND(store, root, id, messages)
if: Checkpoint id unknown? | yes: end: Error
step: Undo this checkpoint and every later one
step: For each path, take the state saved by the oldest of them
if: A folder on any path is a link? | yes: end: Error, nothing changed
loop:
if: More paths, in sorted order? | no: exit
if: Did the file not exist then? | yes: step: Delete it if present | again
step: Remove any link or file there, write a new file from the copy
again:
step: Delete the undone checkpoints and their copies
if: Messages given? | yes: step: Keep only those before the prompt
end: Return restored, deleted and messages
```

`before_write` runs inside the edit tool before every change, and saves each file once per checkpoint.

```flowchart
start: BEFORE_WRITE(store, root, path)
if: Path outside the root, or through a link? | yes: end: Error
if: No checkpoint started? | yes: end: Error
if: Path already saved in this checkpoint? | yes: end: Return false: first touch wins
if: There, but not a file? | yes: end: Error
if: File exists? | yes: step: Copy its bytes to copies/<n>
step: Record the path with its copy, or "did not exist"
end: Return true
```

## Algorithm

The same path through `rewind` in words. Steps 1 and 2 work out what each file should go back to, steps 3 and 4 change the disk, and steps 5 and 6 tidy up.

1. **Find:** Look up the checkpoint. It and every later one are undone, because the later ones were built on it. An unknown id is an error. {lines 1-4}
2. **Choose:** Walk the undone checkpoints from newest to oldest into a map. The oldest is written last, so each path gets the state it had when the chosen prompt began. If a folder on any of these paths is now a symbolic link, stop with an error before anything changes, because a write through it could land outside the root. {lines 5-9}
3. **Delete:** Go through the paths in sorted order. A path that did not exist then is deleted if anything is there now. {lines 11-15}
4. **Restore:** For every other path, check its folders again, read the copy, remove any link or file there, and create a new file, creating missing folders. The new file is created only if nothing has that name, so the write never goes through a link at that path, even one that appears in between. {lines 16-21}
5. **Discard:** Delete the undone checkpoints and their copies, then save the index. {lines 22-24}
6. **Cut:** If messages were given, keep only those before the checkpoint's prompt. {lines 25-28}

## Pseudocode

The exact version of all four functions. Line numbers on this page refer to `REWIND` unless another function is named.

```pseudocode
REWIND(store, root, id, messages)
 1  index ← LOAD(store)
 2  p ← position of id in index.checkpoints
 3  if there is none then error "unknown checkpoint"
 4  undone ← index.checkpoints[p..end)
 5  wanted ← empty map
 6  for each c in undone, newest first do
 7      for each {path, saved} in c.files do
 8          wanted[path] ← saved                     ▷ the oldest checkpoint wins
 9  if a folder of root/rel is a link, for any rel in wanted, then error  ▷ before any change
10  restored, deleted ← [], []
11  for each rel in sorted keys of wanted do
12      full ← root/rel; check its folders again    ▷ just before the change
13      if wanted[rel] = null then
14          if full exists then
15              delete full; append rel to deleted
16      else
17          data ← the bytes of store/copies/wanted[rel]
18          if full is a link or a file then delete full ▷ never write through it
19          create the missing parent folders of full
20          create a file at full only if none is there; write data
21          append rel to restored
22  delete the copies of every checkpoint in undone
23  index.checkpoints ← index.checkpoints[0..p)      ▷ later timeline is gone
24  SAVE(store, index)
25  result ← {restored, deleted}
26  if messages ≠ null then
27      result.messages ← messages[0..undone[0].message_index)
28  return result
```

```pseudocode
BEFORE_WRITE(store, root, path)
 1  rel ← RELATIVE(root, path)                       ▷ error if outside root or through a link
 2  index ← LOAD(store)
 3  if index.checkpoints is empty then error "no checkpoint has been started"
 4  current ← last of index.checkpoints
 5  if rel is in current.files then return false     ▷ first touch wins
 6  saved ← null                                     ▷ null: did not exist
 7  if root/rel exists then
 8      if root/rel is not a file then error "not a file"
 9      saved ← index.next_copy
10      index.next_copy ← index.next_copy + 1
11      copy the bytes of root/rel to store/copies/saved
12  append {path: rel, saved} to current.files        ▷ after the copy
13  SAVE(store, index)
14  return true
```

```pseudocode
BEGIN(store, id, message_index, max)
1  index ← LOAD(store)
2  if id is in index.checkpoints then error "checkpoint already exists"
3  append {files: [], id, message_index} to index.checkpoints
4  dropped ← the oldest checkpoints beyond max               ▷ max defaults to 100
5  remove dropped from index.checkpoints and delete their copies
6  SAVE(store, index)
7  return the ids of dropped
```

```pseudocode
LIST_CHECKPOINTS(store)
1  for each c in LOAD(store).checkpoints do           ▷ oldest first
2      yield {id: c.id, message_index: c.message_index, files: sorted paths}
```

Behind these lines:

- `RELATIVE` resolves `.` and `..` as text, inside `root` only, then refuses the path if any part of it below `root` is a symbolic link, even a link that stays inside. `rewind` checks each path again just before changing it.
- Every file written (a copy, a restored file, the index) is created only if nothing has that name, not even a link, so a link planted in the store or the project is never written through.
- `SAVE` writes a temporary file with a random name and renames it, so a crash cannot leave half an index.
- `BEGIN` also refuses a `max` below 1 before line 1.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Save every edit, or the first?** First touch wins, because the copy is the file as the prompt found it (`BEFORE_WRITE` line 5). A later copy would hold the agent's own half-finished work.
- **Per-file copies, or git?** Per-file copies, so no git is needed and the user's repository is never touched. Gemini CLI and Cline use git snapshots instead.
- **What can it not undo?** ==Changes made by shell commands==, other programs or the user. Only writes through `before_write` are recorded.
- **What if a link sits where a file was?** It is never written through. `rewind` removes it and writes a new file (pseudocode line 18).
- **What about a linked folder?** `before_write` refuses any link on the path, so a file outside the root is never copied into the store. `rewind` refuses the whole rewind if a folder on any path has become a link, so it never writes outside the root. ==Run rewind while no other tool or command is running==: a folder swapped for a link at the exact moment between the last check and the write can still win, and closing that fully needs directory-relative opening (`openat2` on Linux), which Node and Rust's standard library do not offer.
- **What if something else changed the file since?** It is overwritten. `restored` and `deleted` say what changed.
- **What happens to later checkpoints?** They are discarded (pseudocode line 23), because they belong to an undone timeline.
- **What about a limit of 0?** It is refused with an error, because it would drop the checkpoint just created. The default limit is 100.
- **Files, conversation, or both?** Files always; messages only if passed. Save the cut list with session-resume's `append_compaction`, so a resumed session starts from it.
- **Where does the store live?** Outside every directory the edit tool can write. Otherwise the model could edit the copies, and a rewind would write whatever it put there.

## Use it

Call `begin` each time a user prompt is added, and `before_write` inside the write tool before it changes anything. When the user picks a prompt to go back to, call `rewind` and carry on with the messages it returns.

```python
from checkpoints import begin, before_write, rewind
STORE, ROOT = "/home/me/.agent/checkpoints/app", "/work/app"   # store outside ROOT

def write_file(path, content):        # the agent's write tool; path already resolved
    before_write(STORE, ROOT, path)
    with open(ROOT + "/" + path, "w") as f:
        f.write(content)

messages.append({"role": "user", "content": prompt})
begin(STORE, "p%d" % len(messages), len(messages) - 1)
# ... agent loop runs, calling write_file ...
messages = rewind(STORE, ROOT, "p7", messages)["messages"]   # user picked p7
```

## Code

The same function in three languages. Each file is complete on its own and writes `index.json` byte for byte the same way.

{{code}}

## On local models

Small models edit files in ways large hosted ones rarely do. These are the cases this function was written around.

- **Many edits to one file:** First touch wins keeps one copy, taken from before the turn, so a rewind still goes back to the start.
- **Paths with `..`:** Models write `../src/x.py` when they mean `src/x.py`. A path outside the root is refused before anything is saved; return the error to the model so it can try again.
- **Editing through the shell:** Changes made with `echo ... > file` or `sed -i` are not recorded. Give the model a write tool and tell it to use it.
- **The rewound model repeats itself:** After a full rewind the model sees the same prompt with no memory of the failed attempt, and often fails the same way. Rewind only the files and say what went wrong.

## How it was tested

{{verified}}

## In real tools

Four tools that offer the same undo, and what each does differently. Nothing here is copied from them.

- **Claude Code:** [Checkpointing](https://code.claude.com/docs/en/checkpointing) is documented as a checkpoint per prompt, edit-tool changes only, 100 kept, linked files skipped on rewind.
- **Gemini CLI:** [checkpointing.md](https://github.com/google-gemini/gemini-cli/blob/main/docs/cli/checkpointing.md) describes a shadow git snapshot before each approved file-changing tool; off by default.
- **Cline:** [checkpoints.mdx](https://github.com/cline/cline/blob/main/docs/core-workflows/checkpoints.mdx) describes a shadow git commit after each tool use, with restore of files, task or both.
- **Command Code:** [Checkpoints](https://commandcode.ai/docs/core-concepts/checkpoints) describes a checkpoint per prompt, a backup of each file before `write_file` or `edit_file`.
