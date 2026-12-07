// model_switch - one llm over several models: switch between turns, fall back when one fails.
//
//   const session: Session = { active: "big" };
//   const llm = modelSwitch([["big", bigLlm], ["small", smallLlm]], session);
//   const out = await agentLoop(messages, llm, tools, runTools);   // each reply.model names who answered
//   console.log(modelCommand("/model small", models, session));     // the next turn goes to small
//
// models: [name, llm] pairs, in fallback order. session: an object the caller keeps and the wrapper updates.
// Independent reference code. Not the source of any product.

type ToolCall = { id: string; type: "function"; function: { name: string; arguments: string } };
type Message = {
  role: string;
  content: string;
  tool_calls?: ToolCall[];
  tool_call_id?: string;
  [key: string]: unknown; // reasoning fields some clients keep
};
type Tool = { type: "function"; function: { name: string; description?: string; parameters?: unknown } };
type Reply = { message: Message; finish_reason?: string; [key: string]: unknown };
type LLM = (messages: Message[], tools?: Tool[] | null) => Promise<Reply>;
type Switched = (messages: Message[], tools?: Tool[] | null) => Promise<Reply & { model: string }>;
export type Fallback = { call: number; model: string; kind: string; error: string };
export type Session = {
  active: string;
  answered?: string;
  owners?: [number, string][];
  length?: number;
  log?: Fallback[];
  calls?: number;
};

const REASONING_KEYS = ["reasoning_content", "reasoning", "thinking", "reasoning_details"] as const;
const NO_TOOLS = ["does not support tools", "tools param requires"] as const; // Ollama; llama.cpp without --jinja
const MAX_LOG = 20; // fallback records kept in session.log, newest last
const MAX_ERROR = 200; // code points of an error kept in a record

export function modelSwitch(models: [string, LLM][], session: Session): Switched {
  const names = models.map(([name]) => name);
  if (names.length === 0) throw new Error("model_switch: no models given");
  if (new Set(names).size !== names.length) throw new Error("model_switch: model names must be unique");
  checkActive(session, names);
  session.answered ??= "";
  session.owners ??= [];
  session.length ??= 0;
  session.log ??= [];
  session.calls ??= 0;

  return async function llm(messages: Message[], tools?: Tool[] | null): Promise<Reply & { model: string }> {
    // 1. Order: the active model first, then the others in the order given.
    const active = checkActive(session, names);
    const order = [...models.filter(([name]) => name === active), ...models.filter(([name]) => name !== active)];
    session.calls = (session.calls ?? 0) + 1;
    const failed: string[] = [];

    // 2. The conversation got shorter (compacted, rewound): credit what is left to the last model.
    let owners = session.owners ?? [];
    if (messages.length < (session.length ?? 0)) {
      owners = session.owners = session.answered ? [[0, session.answered]] : [];
    }

    for (const [name, model] of order) {
      // 3. Leave out the reasoning other models wrote; the model's own is sent back unchanged.
      const request = forModel(messages, owners, name);
      let reply: Reply;
      try {
        reply = await model(request, tools);
      } catch (e) {
        // 4. Fall back only on failures another model could avoid; the rest propagate unchanged.
        const text = e instanceof Error ? e.message : String(e);
        const kind = classify(text);
        if (kind === null) throw e;
        const error = Array.from(text).slice(0, MAX_ERROR).join("");
        failed.push(name + ": " + error);
        session.log = [...(session.log ?? []), { call: session.calls, model: name, kind, error }].slice(-MAX_LOG);
        continue;
      }

      // 5. Remember which model wrote the message that goes at this position, and report it.
      if (owners.length === 0 || owners[owners.length - 1][1] !== name) {
        session.owners = [...owners, [messages.length, name]];
      }
      session.answered = name;
      session.length = messages.length;
      return { ...reply, model: name };
    }

    // 6. Every model failed in a way worth retrying elsewhere.
    throw new Error("model_switch: every model failed: " + failed.join("; "));
  };
}

// "/model" lists the models; "/model NAME" makes NAME active from the next call. null: not a /model command.
export function modelCommand(text: string, models: [string, LLM][], session: Session): string | null {
  const words = text.split(/\s+/).filter((w) => w !== "");
  if (words.length === 0 || words[0] !== "/model") return null;
  const names = models.map(([name]) => name);
  const available = "Available: " + names.join(", ") + ".";
  if (words.length === 1) return "Active model: " + session.active + ". " + available;
  const wanted = words.slice(1).join(" ");
  if (!names.includes(wanted)) return "Unknown model " + wanted + ". " + available;
  session.active = wanted;
  return "Now using " + wanted + ". The conversation carries over.";
}

function checkActive(session: Session, names: string[]): string {
  if (!names.includes(session.active)) {
    throw new Error("model_switch: the active model must be one of " + names.join(", "));
  }
  return session.active;
}

// The kind of failure, read from the client's error text, or null when the request itself is at fault.
function classify(error: string): string | null {
  if (error.startsWith("cannot reach ") || error.startsWith("cannot read the response")) {
    return "unreachable"; // connection refused, DNS failure, timeout, connection dropped
  }
  if (!error.startsWith("HTTP ")) return null; // not an error from the server: a bad reply or a bug
  const lower = error.toLowerCase();
  for (const phrase of NO_TOOLS) {
    if (lower.includes(phrase)) return "no_tools";
  }
  const status = error.slice(5, 8);
  if (status === "404") return "not_found"; // this server does not have the model
  if (status === "408" || status === "429" || status.startsWith("5")) return "overloaded";
  return null; // 400 bad request, 401 bad key, 413 too long, ...: fix the request or the setup
}

// The messages as model `name` should see them. owners: [start index, model] pairs, in order.
function forModel(messages: Message[], owners: [number, string][], name: string): Message[] {
  const out: Message[] = [];
  let k = 0;
  let owner = "";
  for (let i = 0; i < messages.length; i++) {
    while (k < owners.length && owners[k][0] <= i) {
      owner = owners[k][1];
      k += 1;
    }
    const m = messages[i];
    out.push(m.role === "assistant" && owner !== "" && owner !== name ? withoutReasoning(m) : m);
  }
  return out;
}

// A copy without reasoning fields or <think> text, which only the model that wrote them understands.
function withoutReasoning(message: Message): Message {
  const clean: Message = { role: message.role, content: "" };
  for (const [key, value] of Object.entries(message)) {
    if (!(REASONING_KEYS as readonly string[]).includes(key)) clean[key] = value;
  }
  clean.content = stripThink(message.content || "");
  return clean;
}

// Remove every <think>...</think>, and text before a lone </think>. 7 and 8 are the tag lengths.
function stripThink(content: string): string {
  let found = false;
  let end: number;
  // rule: allow R2 because each turn removes a tag, so the text shrinks
  while ((end = content.indexOf("</think>")) >= 0) {
    const start = content.indexOf("<think>");
    content = start >= 0 && start < end ? content.slice(0, start) + content.slice(end + 8) : content.slice(end + 8);
    found = true;
  }
  return found ? content.trim() : content;
}
