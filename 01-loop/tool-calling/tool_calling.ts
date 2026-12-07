// tool_calling - run the tool calls in an assistant message and return one tool message per call.
//
//   const handlers = { read_file: (args: Args) => readFileSync(String(args.path), "utf8") };
//   messages.push(reply.message, ...(await runToolCalls(reply.message, tools, handlers)));
//
// tools: the definitions sent to the model. handlers: tool name -> (args) => string or Promise<string>.
// Throws only for maxResultChars < 1: every other problem becomes that call's content, so the model can fix it.
// Independent reference code. Not the source of any product.

type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
type Args = { [key: string]: Json };
type ToolCall = { id: string; type: "function"; function: { name: string; arguments: string } };
type Message = { role: string; content: string; tool_calls?: ToolCall[]; tool_call_id?: string };
type Tool = { type: "function"; function: { name: string; description?: string; parameters?: unknown } };
type Handler = (args: Args) => string | Promise<string>;
type Schema = { properties?: unknown; required?: unknown };

const EMPTY_RESULT = "(no output)";
const PREVIEW_CHARS = 200;
const HEX = "0123456789abcdefABCDEF";
const WHOLE_NUMBER = /^-?[0-9]{1,15}$/; // short enough to be exact in every language
const ARTICLES: { readonly [type: string]: string } = {
  string: "a string", number: "a number", integer: "an integer",
  boolean: "a boolean", array: "an array", object: "an object",
} as const;

export async function runToolCalls(message: Message, tools: Tool[] | null, handlers: { [name: string]: Handler },
                                   options: { maxResultChars?: number } = {}): Promise<Message[]> {
  const maxResultChars = options.maxResultChars ?? 8000;
  if (!Number.isInteger(maxResultChars) || maxResultChars <= 0) {
    throw new Error("tool_calling: max_result_chars must be a positive integer");
  }
  const schemas = new Map<string, Schema>(); // tool name -> JSON Schema of its parameters
  for (const tool of tools ?? []) {
    const fn = tool.function ?? {};
    schemas.set(fn.name, (fn.parameters ?? {}) as Schema);
  }
  const available = [...schemas.keys()].filter((name) => Object.hasOwn(handlers, name)).join(", ") || "none";

  const results: Message[] = [];
  for (const call of message.tool_calls ?? []) {
    const fn = call.function ?? {};
    let content = await runOne(fn.name || "", fn.arguments, schemas, handlers, available);
    // 6. Never send empty content (some chat templates reject it), and keep it short.
    content = content || EMPTY_RESULT;
    const chars = Array.from(content);
    if (chars.length > maxResultChars) {
      // Keep the start and the end: errors and test summaries are usually last.
      const head = Math.ceil(maxResultChars / 2), tail = Math.floor(maxResultChars / 2);
      content = chars.slice(0, head).join("") + "\n[... " + (chars.length - maxResultChars) +
        " characters not shown. Ask for a smaller part if you need them.]\n" +
        chars.slice(chars.length - tail).join("");
    }
    results.push({ role: "tool", tool_call_id: call.id || "", content });
  }
  return results;
}

async function runOne(name: string, raw: unknown, schemas: Map<string, Schema>,
                      handlers: { [name: string]: Handler }, available: string): Promise<string> {
  // 1. The tool must be defined and have a handler.
  const schema = schemas.get(name);
  if (schema === undefined || !Object.hasOwn(handlers, name)) {
    return 'Error: there is no tool named "' + name + '". Available tools: ' + available +
      ". Call one of these by its exact name.";
  }
  const properties = isObject(schema.properties as Json) ? (schema.properties as Args) : null;
  const required = Array.isArray(schema.required) ? (schema.required as unknown[]) : [];

  const error = (problem: string, fix = "the arguments as one JSON object"): string => {
    // Every argument error lists the expected parameters, so the model can rebuild the whole call.
    const listed = Object.entries(properties ?? {}).map(([key, spec]) =>
      key + " (" + typeOf(spec) + (required.includes(key) ? ", required" : "") + ")");
    const expected = listed.length > 0 ? "\nExpected parameters: " + listed.join(", ") + "." : "";
    return "Error: the arguments for " + name + problem + expected + "\nCall " + name + " again with " + fix + ".";
  };

  // 2. Parse the arguments. Repairs: empty -> {}, and JSON encoded twice -> decode again.
  let args = raw as Json;
  if (raw === undefined || raw === null || (typeof raw === "string" && raw.trim() === "")) {
    args = {};
  } else if (typeof raw === "string") {
    try {
      args = JSON.parse(raw);
    } catch {
      try {
        args = JSON.parse(repairStrings(raw)); // second chance, see repairStrings
      } catch {
        return error(" are not valid JSON: " + preview(raw));
      }
    }
    if (typeof args === "string") {
      try {
        args = JSON.parse(args);
      } catch { // rule: allow R7 because a plain string is kept and reported as "not an object" below
      }
    }
  }

  // 3. The arguments must be an object.
  if (!isObject(args)) {
    return error(" must be a JSON object, not " + kind(args) + ".");
  }

  // 4. Check them against the schema, all problems at once, making the small repairs it allows.
  const [fixed, problems] = checkArguments(args, properties, required);
  if (problems.length > 0) {
    return error(" have problems:\n- " + problems.join("\n- "), "corrected arguments");
  }

  // 5. Run the handler. A failure is reported to the model, not thrown.
  try {
    return await handlers[name](fixed);
  } catch (e) {
    const text = e instanceof Error ? e.message : String(e);
    return "Error: the tool " + name + " failed: " + (text || "(no message)") +
      "\nFix the problem or try a different approach.";
  }
}

function checkArguments(args: Args, properties: Args | null, required: unknown[]): [Args, string[]] {
  // null for an optional parameter means "not given": small models often send "offset": null.
  const fixed: Args = Object.fromEntries(Object.entries(args).filter(([k, v]) => v !== null || required.includes(k)));
  const problems = required.filter((key) => typeof key === "string" && !Object.hasOwn(args, key))
    .map((key) => 'missing required parameter "' + key + '"');
  if (properties === null) {
    return [fixed, problems]; // no properties listed: accept any keys
  }
  for (let [key, value] of Object.entries(fixed)) {
    if (!Object.hasOwn(properties, key)) {
      // Rejected, not ignored: a misspelt optional parameter would otherwise vanish silently.
      problems.push('unknown parameter "' + key + '"');
      continue;
    }
    const spec = properties[key], wanted = typeOf(spec);
    // Small models often quote numbers and booleans. Undo that when the schema is clear.
    if (typeof value === "string" && (wanted === "integer" || wanted === "number") && WHOLE_NUMBER.test(value)) {
      value = fixed[key] = Number(value);
    } else if (wanted === "boolean" && (value === "true" || value === "false")) {
      value = fixed[key] = value === "true";
    }
    const got = kind(value), whole = Number.isInteger(value);
    if (Object.hasOwn(ARTICLES, wanted) && got !== ARTICLES[wanted] && !(wanted === "integer" && whole)) {
      problems.push('"' + key + '" must be ' + ARTICLES[wanted] + ", not " + got);
    } else if (isObject(spec) && Array.isArray(spec.enum)) {
      // Compare as JSON text, so true is not 1 and the three languages agree.
      const choices = spec.enum.map((v) => JSON.stringify(v)), text = JSON.stringify(value);
      if (!choices.includes(text)) {
        problems.push('"' + key + '" must be one of ' + choices.join(", ") + ", not " + preview(text));
      }
    }
  }
  return [fixed, problems];
}

// Inside string literals only: escape raw newlines, returns and tabs, and double a backslash
// that starts an invalid escape (a regex's \d, a Windows path). A valid document never changes.
function repairStrings(text: string): string {
  let out = "", inside = false, i = 0;
  while (i < text.length) {
    let c = text[i];
    if (c === "\\" && inside) {
      const after = text.slice(i + 1, i + 2), hex4 = text.slice(i + 2, i + 6);
      if ((after !== "" && '"\\/bfnrt'.includes(after)) ||
          (after === "u" && hex4.length === 4 && [...hex4].every((h) => HEX.includes(h)))) {
        out += c + after;
        i += 2;
        continue;
      }
      c = "\\\\";
    } else if (c === '"') {
      inside = !inside;
    } else if (inside) {
      c = ({ "\n": "\\n", "\r": "\\r", "\t": "\\t" } as { [c: string]: string })[c] ?? c;
    }
    out += c;
    i += 1;
  }
  return out;
}

// The type a parameter's schema names, or "any" when it names none (or a list of types).
function typeOf(spec: Json): string {
  return isObject(spec) && typeof spec.type === "string" ? spec.type : "any";
}

// How error messages name a JSON value.
function kind(value: Json): string {
  return value === null ? "null" : Array.isArray(value) ? "an array" : ARTICLES[typeof value];
}

function isObject(value: Json): value is Args {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

// Quote at most PREVIEW_CHARS characters (code points) of what the model sent.
function preview(text: string): string {
  const chars = Array.from(text);
  return chars.length <= PREVIEW_CHARS ? text : chars.slice(0, PREVIEW_CHARS).join("") + "...";
}
