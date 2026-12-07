// session_diff - every file the agent changed this session, as one unified diff per file.
//
//   const out = sessionDiff("/work/app", { "src/a.py": "/store/copies/1", "notes.md": null });
//   console.log(out.summary);                                  // a line per file, then the total
//   const patch = out.files.map((f) => f.diff).join("");       // one patch for the whole session
//
// saved: path relative to root -> file holding its bytes before the agent first changed it, or null
// if it did not exist then. Returns {files, added, removed, summary}; unchanged files are left out.
// Independent reference code. Not the source of any product.

import { readFileSync, statSync } from "node:fs";

export type FileDiff = { path: string; status: string; added: number; removed: number; note: string; diff: string };
export type SessionDiff = { files: FileDiff[]; added: number; removed: number; summary: string };
type Edit = [string, string]; // [" " | "-" | "+", line]

const CONTEXT = 3; // unchanged lines shown around each change, as in diff -u and git diff
const BINARY = "binary or not UTF-8, not diffed";
const ENDINGS = "only line endings changed";
const NO_NEWLINE = "\\ No newline at end of file\n";

export function sessionDiff(
  root: string,
  saved: Record<string, string | null>,
  maxBytes = 1_000_000,
  maxChanges = 1_000,
): SessionDiff {
  if (maxBytes < 1) throw new Error("session_diff: max_bytes must be at least 1");
  if (maxChanges < 1) throw new Error("session_diff: max_changes must be at least 1");
  const files: FileDiff[] = [];
  let [added, removed] = [0, 0];
  // 1. Take the paths in sorted order (code point order, the same in all three languages).
  const paths = Object.keys(saved).sort((p, q) => Buffer.compare(Buffer.from(p), Buffer.from(q)));
  for (const path of paths) {
    // 2. Read the saved copy and the file as it is now. Skip it if nothing differs.
    const copy = saved[path];
    let before: Buffer | null = null;
    if (copy !== null) {
      if (!isFile(copy)) throw new Error("session_diff: saved copy not found: " + copy);
      before = readFileSync(copy);
    }
    const full = root + "/" + path;
    const after = isFile(full) ? readFileSync(full) : null;
    if (before === null ? after === null : after !== null && before.equals(after)) continue;
    const entry = diffFile(path, before, after, maxBytes, maxChanges);
    files.push(entry);
    added += entry.added;
    removed += entry.removed;
  }
  // 7. One summary line per file, then the total.
  const lines = files.map((f) => f.status + " " + f.path + (f.note ? ` (${f.note})` : ` +${f.added} -${f.removed}`));
  const total = `${files.length} file${files.length === 1 ? "" : "s"} changed, +${added} -${removed}`;
  lines.push(files.length ? total : "no files changed");
  return { files, added, removed, summary: lines.join("\n") };
}

function isFile(path: string): boolean {
  return statSync(path, { throwIfNoEntry: false })?.isFile() ?? false;
}

function diffFile(path: string, before: Buffer | null, after: Buffer | null, maxBytes: number, maxChanges: number) {
  // 3. The status follows from which side is missing.
  const status = before === null ? "added" : after === null ? "deleted" : "changed";
  const entry: FileDiff = { path, status, added: 0, removed: 0, note: "", diff: "" };
  const old = before ?? Buffer.alloc(0);
  const now = after ?? Buffer.alloc(0);
  // 4. Report, but do not diff, content that is too big, binary, or differs only in line endings.
  if (Math.max(old.length, now.length) > maxBytes) {
    entry.note = `too large to diff, over ${maxBytes} bytes`;
    return entry;
  }
  const [oldText, newText] = [decode(old), decode(now)];
  if (oldText === null || newText === null) {
    entry.note = BINARY;
    return entry;
  }
  if (status === "changed" && oldText.replaceAll("\r\n", "\n") === newText.replaceAll("\r\n", "\n")) {
    entry.note = ENDINGS;
    return entry;
  }
  // 5. Find the shortest edit script, giving up beyond maxChanges lines added plus removed.
  const script = editScript(splitLines(oldText), splitLines(newText), maxChanges);
  if (script === null) {
    entry.note = `too large to diff, over ${maxChanges} lines changed`;
    return entry;
  }
  entry.added = script.filter(([tag]) => tag === "+").length;
  entry.removed = script.filter(([tag]) => tag === "-").length;
  // 6. Write the headers and the hunks. An empty file added or emptied has no hunks.
  let head = before === null ? "--- /dev/null\n" : "--- a/" + path + "\n";
  head += after === null ? "+++ /dev/null\n" : "+++ b/" + path + "\n";
  const hunks = renderHunks(script);
  entry.diff = hunks ? head + hunks : "";
  return entry;
}

function decode(data: Buffer): string | null {
  // A NUL byte or invalid UTF-8 means binary: a line diff of it would be noise.
  if (data.includes(0)) return null;
  try {
    return new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(data);
  } catch {
    return null;
  }
}

function splitLines(text: string): string[] {
  // Each line keeps its "\n", so "\r\n" stays in the text and a missing last newline shows.
  const parts = text.split("\n");
  const last = parts.pop() ?? "";
  return parts.map((p) => p + "\n").concat(last ? [last] : []);
}

function editScript(a: string[], b: string[], maxChanges: number): Edit[] | null {
  // Myers' greedy algorithm: v[k] is the furthest x reached on diagonal k = x - y after d edits.
  if (!a.length || !b.length) {
    return a.map((line): Edit => ["-", line]).concat(b.map((line): Edit => ["+", line]));
  }
  const n = a.length;
  const m = b.length;
  const limit = Math.min(n + m, maxChanges);
  const off = limit + 1;
  const v: number[] = new Array<number>(2 * limit + 3).fill(0);
  const trace: number[][] = [];
  for (let d = 0; d <= limit; d++) {
    trace.push(v.slice());
    for (let k = -d; k <= d; k += 2) {
      const down = k === -d || (k !== d && v[off + k - 1] < v[off + k + 1]);
      let x = down ? v[off + k + 1] : v[off + k - 1] + 1;
      let y = x - k;
      while (x < n && y < m && a[x] === b[y]) {
        [x, y] = [x + 1, y + 1];
      }
      v[off + k] = x;
      if (x >= n && y >= m) return backtrack(a, b, trace, off);
    }
  }
  return null;
}

function backtrack(a: string[], b: string[], trace: number[][], off: number): Edit[] {
  // Walk the saved rounds from the end back to the start, one edit per round.
  const script: Edit[] = [];
  let x = a.length;
  let y = b.length;
  for (let d = trace.length - 1; d > 0; d--) {
    const v = trace[d];
    const k = x - y;
    const down = k === -d || (k !== d && v[off + k - 1] < v[off + k + 1]);
    const px = down ? v[off + k + 1] : v[off + k - 1];
    const py = px - (down ? k + 1 : k - 1);
    while (x > px && y > py) {
      [x, y] = [x - 1, y - 1];
      script.push([" ", a[x]]);
    }
    if (down) {
      y--;
      script.push(["+", b[y]]);
    } else {
      x--;
      script.push(["-", a[x]]);
    }
  }
  for (let i = x - 1; i >= 0; i--) script.push([" ", a[i]]);
  // Within each run of changes put the removed lines first, as diff -u and git do.
  const ordered: Edit[] = [];
  let held: Edit[] = [];
  for (const edit of script.reverse()) {
    if (edit[0] === "+") {
      held.push(edit);
    } else if (edit[0] === "-") {
      ordered.push(edit);
    } else {
      ordered.push(...held, edit);
      held = [];
    }
  }
  return ordered.concat(held);
}

function renderHunks(script: Edit[]): string {
  // Group the changes with CONTEXT lines around each; groups that overlap or touch become one hunk.
  const spans: [number, number][] = [];
  script.forEach(([tag], i) => {
    if (tag === " ") return;
    const last = spans[spans.length - 1];
    if (last && i - CONTEXT <= last[1]) last[1] = Math.min(script.length, i + CONTEXT + 1);
    else spans.push([Math.max(0, i - CONTEXT), Math.min(script.length, i + CONTEXT + 1)]);
  });
  const oldAt = [0]; // old and new line counts before each script entry
  const newAt = [0];
  for (const [tag] of script) {
    oldAt.push(oldAt[oldAt.length - 1] + (tag !== "+" ? 1 : 0));
    newAt.push(newAt[newAt.length - 1] + (tag !== "-" ? 1 : 0));
  }
  let out = "";
  for (const [start, end] of spans) {
    out += `@@ -${span(oldAt[start], oldAt[end])} +${span(newAt[start], newAt[end])} @@\n`;
    for (const [tag, line] of script.slice(start, end)) {
      out += line.endsWith("\n") ? tag + line : tag + line + "\n" + NO_NEWLINE;
    }
  }
  return out;
}

function span(start: number, end: number): string {
  // GNU style: "5" for one line, "5,3" for three, and "4,0" (the line before) for none.
  if (end - start === 1) return String(start + 1);
  return `${end > start ? start + 1 : start},${end - start}`;
}
