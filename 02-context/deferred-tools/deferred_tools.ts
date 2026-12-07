// deferred_tools - send a one-line index of many tools, and full definitions only of those the model loads.
//
//   let state = deferredTools(tools, [], null, { keep: ["read_file"] });          // first request
//   state = deferredTools(tools, state.loaded, args, { keep: ["read_file"] });    // the model called load_tools
//   // send state.tools with the next request; state.content is the tool result for that call
//
// tools: OpenAI tool definitions. Returns {tools, loaded, content}; the inputs are not changed.
// Independent reference code. Not the source of any product.

type Tool = {
  type: string;
  function: {
    name?: unknown;
    description?: string;
    parameters?: { type?: string; properties?: Record<string, unknown> };
  };
};
type State = { tools: Tool[]; loaded: string[]; content: string };
type Options = { keep?: string[]; maxLoaded?: number; maxResults?: number };

const LOAD_TOOLS = "load_tools";
const INTRO =
  "Load the full definitions of more tools so that you can call them. Give exact names from " +
  "this list, or a few words to search for. Tools you can load:";
const HOW = 'load_tools needs a JSON object such as {"names": ["read_file"]} or {"query": "edit a file"}.';
const HINT = "Use an exact name from the list in the load_tools description, or other search words.";
const PUNCTUATION = ".,;:!?\"'`()[]{}";
const STOP_WORDS = ["the", "and", "for", "with", "from", "that", "this", "tool", "tools"] as const;
const LINE_CHARS = 80;

export function deferredTools(
  tools: Tool[],
  loaded: string[] = [],
  args: string | null = null,
  { keep = [], maxLoaded = 10, maxResults = 5 }: Options = {},
): State {
  if (maxLoaded < 1) throw new Error("deferred_tools: max_loaded must be 1 or more");
  if (maxResults < 1) throw new Error("deferred_tools: max_results must be 1 or more");
  // 1. Index: every tool by name, and one line for each tool that is not kept.
  const keepSet = new Set(keep);
  const byName = new Map<string, Tool>();
  const lower = new Map<string, string>();
  const kept: Tool[] = [];
  const index: string[] = [];
  for (const tool of tools) {
    const name = tool.function?.name;
    if (typeof name !== "string" || !name) throw new Error("deferred_tools: every tool needs a function name");
    if (byName.has(name) || name === LOAD_TOOLS) throw new Error(`deferred_tools: two tools are named "${name}"`);
    byName.set(name, tool);
    lower.set(name.toLowerCase(), name);
    if (keepSet.has(name)) {
      kept.push(tool);
    } else {
      const first = (tool.function.description || "").trim().split("\n")[0];
      index.push("- " + name + ": " + clip(first, LINE_CHARS));
    }
  }
  for (const name of keep) {
    if (!byName.has(name)) throw new Error(`deferred_tools: "${name}" in keep is not in tools`);
  }
  let names = [...new Set(loaded)]; // drop repeats, keep the order of loading
  for (const name of names) {
    if (!byName.has(name) || keepSet.has(name)) {
      throw new Error(`deferred_tools: "${name}" in loaded is not a deferred tool`);
    }
  }

  // 2. Handle the model's load_tools call, if there is one.
  let content = "";
  if (args !== null) [names, content] = load(args, byName, lower, keepSet, names, maxLoaded, maxResults);

  // 3. Next tools list: kept tools, load_tools, then loaded tools in the order they were loaded.
  //    Loaded tools only ever join at the end, so the start of the request stays the same.
  const meta = index.length ? [loadToolsDefinition(index)] : [];
  const extra = names.map((n) => byName.get(n)).filter((t): t is Tool => t !== undefined);
  return { tools: [...kept, ...meta, ...extra], loaded: names, content };
}

function load(
  text: string,
  byName: Map<string, Tool>,
  lower: Map<string, string>,
  keepSet: Set<string>,
  loaded: string[],
  maxLoaded: number,
  maxResults: number,
): [string[], string] {
  // 2a. Read the arguments; a small model may send "" for {} or text that is not JSON.
  let args: unknown = null;
  try {
    args = text.trim() ? JSON.parse(text) : {};
  } catch {
    args = null; // not JSON: answered below with the expected format
  }
  if (typeof args !== "object" || args === null || Array.isArray(args)) return [loaded, HOW];
  const obj = args as Record<string, unknown>;
  const given = "names" in obj ? obj.names : obj.name; // "name" is a common small-model slip
  const raw: unknown[] = Array.isArray(given) ? given : [given];
  const query = typeof obj.query === "string" ? clip(obj.query.trim(), 200) : "";
  const asked = raw.flatMap((item) => (typeof item === "string" ? split(item) : [])); // "a, b" becomes a and b
  if (!asked.length && !query) return [loaded, HOW];

  // 2b. Exact names, ignoring case. Names not found are searched for as words.
  const wanted: string[] = [];
  const missing: string[] = [];
  for (const w of asked) {
    const found = lower.get(w.toLowerCase());
    if (found === undefined) missing.push(w);
    else wanted.push(found);
  }
  const hits = search(query + " " + missing.join(" "), byName, maxResults);

  // 2c. Load what is new, up to max_loaded; already loaded and kept tools stay as they are.
  const have = new Set(loaded);
  const fresh: string[] = [];
  const already: string[] = [];
  const over: string[] = [];
  for (const name of new Set([...wanted, ...hits])) {
    if (have.has(name) || keepSet.has(name)) already.push(name);
    else if (loaded.length + fresh.length >= maxLoaded) over.push(name);
    else fresh.push(name);
  }
  const show: [boolean, string][] = [
    [fresh.length > 0, "Loaded: " + fresh.join(", ") + ". You can call them now."],
    [already.length > 0, "Already loaded: " + already.join(", ") + "."],
    [over.length > 0, `Not loaded, because at most ${maxLoaded} tools can be loaded: ${over.join(", ")}.`],
    [missing.length > 0, clip("Not found by name: " + missing.join(", "), 200) + "."],
    [query !== "" && !hits.length, 'No tools match "' + query + '".'],
    [!fresh.length && !already.length && !over.length, HINT],
  ];
  const lines = show.filter(([on]) => on).map(([, text]) => text);
  return [[...loaded, ...fresh], lines.join("\n")];
}

function search(text: string, byName: Map<string, Tool>, maxResults: number): string[] {
  // Score every tool, kept ones too. 2 for a word in its name, 1 for a word in its description or arguments.
  const stop: readonly string[] = STOP_WORDS;
  const words = split(text.toLowerCase()).filter((w) => Array.from(w).length >= 3 && !stop.includes(w));
  const scored: [number, number, string][] = [];
  let position = 0;
  for (const [name, tool] of byName) {
    const f = tool.function;
    const params = Object.keys(f.parameters?.properties ?? {});
    const about = [f.description || "", ...params].join(" ").toLowerCase();
    const low = name.toLowerCase();
    let score = 0;
    for (const w of words) score += low.includes(w) ? 2 : about.includes(w) ? 1 : 0;
    if (score) scored.push([-score, position, name]); // best score first, then the order of tools
    position++;
  }
  scored.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  return scored.slice(0, maxResults).map((s) => s[2]);
}

function loadToolsDefinition(index: string[]): Tool {
  // A fresh definition each call, so a caller can change its own copy safely.
  return {
    type: "function",
    function: {
      name: LOAD_TOOLS,
      description: INTRO + "\n" + index.join("\n"),
      parameters: {
        type: "object",
        properties: {
          names: { type: "array", items: { type: "string" }, description: "Exact tool names from the list." },
          query: { type: "string", description: "Words to search for in tool names and descriptions." },
        },
      },
    },
  };
}

function split(text: string): string[] {
  // Words split at commas and spaces, with punctuation trimmed from each end ("read_file()" -> "read_file").
  const words: string[] = [];
  for (const part of text.replaceAll(",", " ").split(/\s+/)) {
    const chars = Array.from(part);
    let start = 0;
    let end = chars.length;
    while (start < end && PUNCTUATION.includes(chars[start])) start++;
    while (end > start && PUNCTUATION.includes(chars[end - 1])) end--;
    if (end > start) words.push(chars.slice(start, end).join(""));
  }
  return words;
}

function clip(text: string, limit: number): string {
  const chars = Array.from(text); // code points, not UTF-16 units
  return chars.length <= limit ? text : chars.slice(0, limit).join("") + "...";
}
