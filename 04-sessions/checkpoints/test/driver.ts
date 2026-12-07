// Test driver: applies a list of operations under $WORKDIR, prints each one's return value.
//
// Ops: begin, before_write, write and delete (the agent's edit tool: before_write,
// then change the file), shell_write, shell_remove and shell_link (changes the checkpoints
// never see: a file written, a folder removed, a file or folder replaced by a symbolic link), rewind, list.
// A failing op records {"error": ...} and the next op runs.

import { isDeepStrictEqual } from "node:util";
import { mkdirSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { begin, beforeWrite, listCheckpoints, rewind } from "../checkpoints.ts";

type Op = {
  op: string; id?: string; message_index?: number; path?: string; content?: string; target?: string; messages?: [];
};

function apply(op: Op, root: string, store: string, cap: number): unknown {
  const kind = op.op;
  if (kind === "begin") {
    return begin(store, op.id as string, op.message_index as number, cap);
  }
  if (kind === "before_write") {
    return beforeWrite(store, root, op.path as string);
  }
  if (kind === "list") {
    return listCheckpoints(store);
  }
  if (kind === "rewind") {
    return rewind(store, root, op.id as string, op.messages);
  }
  let saved: boolean | null = null;
  if (kind === "write" || kind === "delete") {
    saved = beforeWrite(store, root, op.path as string);
  }
  const full = join(root, op.path as string);
  if (kind === "shell_link") {
    rmSync(full, { recursive: true });
    symlinkSync(op.target as string, full);
  } else if (kind === "shell_remove") {
    rmSync(full, { recursive: true });
  } else if (kind === "delete") {
    rmSync(full);
  } else {
    mkdirSync(dirname(full), { recursive: true });
    writeFileSync(full, op.content as string);
  }
  return saved;
}

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  const before = structuredClone(args);
  const results: unknown[] = [];
  for (const op of args.ops as Op[]) {
    try {
      results.push(apply(op, args.root, args.store, args.max_checkpoints ?? 100));
    } catch (e) {
      results.push({ error: e instanceof Error ? e.message : String(e) });
    }
  }
  const changed = !isDeepStrictEqual(args, before);
  console.log(JSON.stringify(changed ? { error: "driver: the function changed its input" } : { result: results }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
