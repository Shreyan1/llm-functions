// checkpoints - undo for an agent's file edits, one checkpoint per user prompt.
//
//   begin(".checkpoints", "p3", messages.length);                        // the user sent prompt 3
//   beforeWrite(".checkpoints", "/work/app", "src/a.py");                // in the edit tool, before it writes
//   const out = rewind(".checkpoints", "/work/app", "p3", messages);    // files and conversation as they were
//
// store: directory holding index.json and copies/. root: absolute project path; paths outside it are
// refused. Paths are POSIX, contents bytes. rewind returns {restored, deleted} (+ messages).
// Independent reference code. Not the source of any product.

import { randomBytes } from "node:crypto";
import {
  closeSync, constants, existsSync, lstatSync, mkdirSync, openSync, readFileSync, renameSync, rmSync, statSync,
  writeFileSync,
} from "node:fs";
import { dirname, join } from "node:path";

type Message = { role: string; content: string; [key: string]: unknown };
type FileRecord = { path: string; saved: string | null };
type Checkpoint = { files: FileRecord[]; id: string; message_index: number };
type Index = { checkpoints: Checkpoint[]; next_copy: number };
type RewindResult = { restored: string[]; deleted: string[]; messages?: Message[] };

export function begin(store: string, checkpointId: string, messageIndex: number, maxCheckpoints = 100): string[] {
  if (maxCheckpoints < 1) throw new Error("checkpoints: max_checkpoints must be at least 1");
  // 1. Open an empty checkpoint for this prompt.
  const index = loadIndex(store);
  const checkpoints = index.checkpoints;
  if (checkpoints.some((c) => c.id === checkpointId)) {
    throw new Error("checkpoints: checkpoint already exists: " + checkpointId);
  }
  checkpoints.push({ files: [], id: checkpointId, message_index: messageIndex });
  // 2. Drop the oldest checkpoints over the cap, with their copies; return their ids.
  const excess = Math.max(0, checkpoints.length - maxCheckpoints);
  const dropped = checkpoints.slice(0, excess);
  index.checkpoints = checkpoints.slice(excess);
  deleteCopies(store, dropped);
  saveIndex(store, index);
  return dropped.map((c) => c.id);
}

export function beforeWrite(store: string, root: string, path: string): boolean {
  // 1. Make the path relative to root; refuse anything outside it or through a link.
  const rel = relativePath(root, path);
  checkLinks(root, rel, true);
  const index = loadIndex(store);
  const current = index.checkpoints.at(-1);
  if (!current) {
    throw new Error("checkpoints: no checkpoint has been started");
  }
  // 2. First touch wins: a later copy would hold the agent's own half-finished edit.
  if (current.files.some((f) => f.path === rel)) {
    return false;
  }
  // 3. Copy the file's bytes to copies/<n>, or record null if it does not exist.
  const full = join(root, rel);
  let saved: string | null = null;
  const stat = statSync(full, { throwIfNoEntry: false });
  if (stat) {
    if (!stat.isFile()) {
      throw new Error("checkpoints: not a file: " + rel);
    }
    saved = String(index.next_copy);
    index.next_copy += 1;
    const copy = join(store, "copies", saved);
    mkdirSync(dirname(copy), { recursive: true });
    if (lstatSync(copy, { throwIfNoEntry: false })) rmSync(copy); // a leftover or a planted link, never written through
    writeNew(copy, readFileSync(full));
  }
  // 4. Write the index after the copy, so it never names a copy that is missing.
  current.files.push({ path: rel, saved });
  saveIndex(store, index);
  return true;
}

export function rewind(store: string, root: string, checkpointId: string, messages?: Message[] | null): RewindResult {
  // 1. Find the checkpoint; it and every later one are undone.
  const index = loadIndex(store);
  const checkpoints = index.checkpoints;
  const position = checkpoints.findIndex((c) => c.id === checkpointId);
  if (position < 0) {
    throw new Error("checkpoints: unknown checkpoint: " + checkpointId);
  }
  const undone = checkpoints.slice(position);

  // 2. Walk newest to oldest, so for each path the oldest saved state wins.
  const wanted = new Map<string, string | null>();
  for (let i = undone.length - 1; i >= 0; i--) {
    for (const f of undone[i].files) {
      wanted.set(f.path, f.saved);
    }
  }

  // 3. In sorted order: write the copy back, or delete a file that did not exist then.
  //    Every path is checked first, so a linked folder refuses the rewind before anything changes,
  //    and again just before it is changed, in case a folder was swapped for a link meanwhile.
  for (const rel of wanted.keys()) {
    checkLinks(root, rel, false);
  }
  const restored: string[] = [];
  const deleted: string[] = [];
  for (const rel of [...wanted.keys()].sort(byCodePoint)) {
    const full = join(root, rel);
    const saved = wanted.get(rel) ?? null;
    checkLinks(root, rel, false);
    if (saved === null) {
      if (lstatSync(full, { throwIfNoEntry: false })) {
        rmSync(full);
        deleted.push(rel);
      }
      continue;
    }
    const data = readFileSync(join(store, "copies", saved));
    const now = lstatSync(full, { throwIfNoEntry: false });
    if (now && (now.isSymbolicLink() || now.isFile())) {
      rmSync(full); // a new file: never write through a link or into a hard-linked file
    }
    mkdirSync(dirname(full), { recursive: true });
    checkLinks(root, rel, false);
    writeNew(full, data);
    restored.push(rel);
  }

  // 4. Discard the undone checkpoints: they describe a timeline that no longer exists.
  deleteCopies(store, undone);
  index.checkpoints = checkpoints.slice(0, position);
  saveIndex(store, index);

  // 5. Cut the conversation to just before that prompt, if messages were given.
  const result: RewindResult = { restored, deleted };
  if (messages !== undefined && messages !== null) {
    result.messages = messages.slice(0, undone[0].message_index);
  }
  return result;
}

export function listCheckpoints(store: string): { id: string; message_index: number; files: string[] }[] {
  // Oldest first, each with the sorted paths it saved.
  return loadIndex(store).checkpoints.map((c) => ({
    id: c.id,
    message_index: c.message_index,
    files: c.files.map((f) => f.path).sort(byCodePoint),
  }));
}

function relativePath(root: string, path: string): string {
  // Worked out on the text; checkLinks then looks at the disk.
  if (!root.startsWith("/")) {
    throw new Error("checkpoints: root must be an absolute path: " + root);
  }
  const rootParts = normalise(root);
  const parts = normalise(path.startsWith("/") ? path : root + "/" + path);
  if (parts.length <= rootParts.length || rootParts.some((part, i) => parts[i] !== part)) {
    throw new Error("checkpoints: path is outside the root: " + path);
  }
  return parts.slice(rootParts.length).join("/");
}

function checkLinks(root: string, rel: string, last: boolean): void {
  // Refuse a symbolic link in a folder of the path (or the file itself, if last): it could lead outside root.
  const parts = rel.split("/");
  for (let i = 1; i < parts.length + (last ? 1 : 0); i++) {
    const prefix = parts.slice(0, i).join("/");
    if (lstatSync(join(root, prefix), { throwIfNoEntry: false })?.isSymbolicLink()) {
      throw new Error("checkpoints: path goes through a symbolic link: " + prefix);
    }
  }
}

function normalise(path: string): string[] {
  // Split an absolute path into parts, dropping "" and "." and applying "..".
  const parts: string[] = [];
  for (const part of path.split("/")) {
    if (part === "..") {
      parts.pop();
    } else if (part !== "" && part !== ".") {
      parts.push(part);
    }
  }
  return parts;
}

// Python and Rust sort by code point; UTF-8 byte order is the same, UTF-16 (the default) is not.
function byCodePoint(a: string, b: string): number {
  return Buffer.compare(Buffer.from(a), Buffer.from(b));
}

function loadIndex(store: string): Index {
  const path = join(store, "index.json");
  if (!existsSync(path)) {
    return { checkpoints: [], next_copy: 1 };
  }
  return JSON.parse(readFileSync(path, "utf8")) as Index;
}

function saveIndex(store: string, index: Index): void {
  // Keys are alphabetical everywhere, so the file is byte-identical whichever language wrote it.
  // Written to a temporary file with a random name and renamed, so a crash mid-write cannot corrupt the index.
  mkdirSync(store, { recursive: true });
  const path = join(store, "index.json");
  const temp = `${path}.${randomBytes(8).toString("hex")}.tmp`;
  writeNew(temp, Buffer.from(JSON.stringify(index, null, 2) + "\n", "utf8"));
  renameSync(temp, path);
}

function writeNew(path: string, data: Buffer): void {
  // Create the file only if nothing has that name, not even a link (O_EXCL), so a write never follows a link.
  const fd = openSync(path, constants.O_WRONLY | constants.O_CREAT | constants.O_EXCL, 0o666);
  try {
    writeFileSync(fd, data);
  } finally {
    closeSync(fd);
  }
}

function deleteCopies(store: string, checkpoints: Checkpoint[]): void {
  for (const checkpoint of checkpoints) {
    for (const f of checkpoint.files) {
      if (f.saved !== null) {
        rmSync(join(store, "copies", f.saved), { force: true });
      }
    }
  }
}
