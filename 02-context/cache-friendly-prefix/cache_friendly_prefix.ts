// cache_friendly_prefix: say how much of the last request a server can reuse, and what broke it. No model call.
//     const report = prefixReport(previous, current);   // {cause: "tools_reordered", at: "tools[0]", ...}
//     current = normaliseRequest(current);              // tools sorted by name, JSON keys sorted
// A request is {messages: [...], tools: [...]} in OpenAI chat format. Both functions return new values.
// Independent reference code. Not the source of any product.

type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
type Obj = { [key: string]: Json };
export type Report = {
  cause: string;
  at: string;
  detail: string;
  shared_items: number;
  shared_tokens: number;
  current_tokens: number;
  previous_text: string;
  current_text: string;
};

const CONTEXT = 20; // code points shown before the first difference
const WIDTH = 60; // code points shown in each excerpt
const NO_BREAK = "No break. Everything the two requests have in common is unchanged.";
const KEY_ORDER = "Same content as before, but the JSON keys are in a different order.";
const REORDERED = "The same tools were sent in a different order.";
const DIGIT_HINT = " The change starts in a number, often a date or a time.";

export function prefixReport(previous: Json, current: Json): Report {
  const [oldTools, oldMessages] = parts(previous, "previous");
  const [newTools, newMessages] = parts(current, "current");
  // 1. Serialise each tool and each message once: compact JSON, keys in the order given.
  const aTools = oldTools.map((t) => JSON.stringify(t));
  const bTools = newTools.map((t) => JSON.stringify(t));
  const aMsgs = oldMessages.map((m) => JSON.stringify(m));
  const bMsgs = newMessages.map((m) => JSON.stringify(m));
  const total = [...bTools, ...bMsgs].reduce((sum, s) => sum + bytes(s), 0);
  // 2. Tools first: hosted APIs build the cached prefix as tools, then system, then messages.
  const t = sameStart(aTools, bTools);
  if (t < Math.max(aTools.length, bTools.length)) {
    const [cause, detail] = toolCause(oldTools, newTools, t);
    return report(bTools.slice(0, t), aTools[t] ?? "", bTools[t] ?? "", cause, "tools[" + t + "]", detail, total);
  }
  // 3. Then messages. Adding messages at the end (or dropping them from the end) breaks nothing.
  const m = sameStart(aMsgs, bMsgs);
  if (m === Math.min(aMsgs.length, bMsgs.length)) {
    return report([...bTools, ...bMsgs.slice(0, m)], "", "", "none", "", NO_BREAK, total);
  }
  // 4. Name the cause of the first changed message.
  const role = String(field(newMessages[m], "role") ?? "");
  let cause = "message_changed";
  let detail = "Message " + m + " (" + role + ") changed since the previous request.";
  if (dumpSorted(oldMessages[m]) === dumpSorted(newMessages[m])) [cause, detail] = ["key_order", KEY_ORDER];
  else if (role === "system") [cause, detail] = ["system_changed", "The system message changed."];
  return report([...bTools, ...bMsgs.slice(0, m)], aMsgs[m], bMsgs[m], cause, "messages[" + m + "]", detail, total);
}

export function normaliseRequest(request: Json): Obj {
  // 5. Tools sorted by name (stable), then every object's keys sorted. Message text is left as it is.
  const [tools] = parts(request, "request");
  const out: Obj = { ...(request as Obj) };
  if (tools.length) out.tools = [...tools].sort((a, b) => compare(toolName(a), toolName(b)));
  return JSON.parse(dumpSorted(out));
}

function parts(request: Json, label: string): [Json[], Json[]] {
  if (request === null || typeof request !== "object" || Array.isArray(request)) {
    throw new Error("cache_friendly_prefix: " + label + " must be an object");
  }
  const tools = request.tools ?? []; // missing or null: none
  const messages = request.messages ?? [];
  if (!Array.isArray(tools) || !Array.isArray(messages)) {
    throw new Error("cache_friendly_prefix: " + label + ".tools and " + label + ".messages must be lists");
  }
  return [tools, messages];
}

// Compact JSON with every object's keys sorted (JSON.stringify calls the replacer on each value).
function dumpSorted(value: Json): string {
  return JSON.stringify(value, (_key, v: Json) =>
    v !== null && typeof v === "object" && !Array.isArray(v)
      ? Object.fromEntries(Object.keys(v).sort(compare).map((k) => [k, v[k]]))
      : v,
  );
}

function compare(a: string, b: string): number {
  return a < b ? -1 : a > b ? 1 : 0;
}

function field(value: Json, key: string): Json | undefined {
  return value !== null && typeof value === "object" && !Array.isArray(value) ? value[key] : undefined;
}

function toolName(tool: Json): string {
  return String(field(field(tool, "function") ?? null, "name") ?? "");
}

function bytes(s: string): number {
  return new TextEncoder().encode(s).length;
}

function sameStart(a: string[], b: string[]): number {
  let n = 0;
  while (n < Math.min(a.length, b.length) && a[n] === b[n]) n++;
  return n;
}

function toolCause(old: Json[], next: Json[], t: number): [string, string] {
  const oldNames = old.map(toolName);
  const newNames = next.map(toolName);
  if (t < old.length && t < next.length) {
    if (dumpSorted(old[t]) === dumpSorted(next[t])) return ["key_order", KEY_ORDER];
    if (oldNames[t] === newNames[t]) return ["tool_changed", 'The definition of tool "' + newNames[t] + '" changed.'];
  }
  if (JSON.stringify([...oldNames].sort(compare)) === JSON.stringify([...newNames].sort(compare))) {
    return ["tools_reordered", REORDERED];
  }
  const known = new Set(oldNames);
  const kept = new Set(newNames);
  let added = newNames.filter((n) => !known.has(n));
  if (!added.length && next.length > old.length) added = newNames.slice(t, t + 1);
  if (added.length) return ["tool_added", 'Tool "' + added[0] + '" was added.'];
  let removed = oldNames.filter((n) => !kept.has(n));
  if (!removed.length) removed = oldNames.slice(t, t + 1);
  return ["tool_removed", 'Tool "' + removed[0] + '" was removed.'];
}

function report(shared: string[], a: string, b: string, cause: string, at: string, detail: string, total: number) {
  // The shared prefix is every matching item plus the matching start of the first changed one.
  const ac = Array.from(a); // code points, not UTF-16 units
  const bc = Array.from(b);
  const d = sameStart(ac, bc);
  const sharedBytes = shared.reduce((sum, s) => sum + bytes(s), 0) + bytes(bc.slice(0, d).join(""));
  if (cause === "system_changed" && d < Math.min(ac.length, bc.length) && /[0-9]/.test(ac[d]) && /[0-9]/.test(bc[d])) {
    detail += DIGIT_HINT;
  }
  const start = Math.max(0, d - CONTEXT);
  return {
    cause, at, detail,
    shared_items: shared.length,
    shared_tokens: Math.ceil(sharedBytes / 4),
    current_tokens: Math.ceil(total / 4),
    previous_text: ac.slice(start, start + WIDTH).join(""),
    current_text: bc.slice(start, start + WIDTH).join(""),
  };
}
