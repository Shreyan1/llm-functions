// llm - the only code in this project that talks to a model (OpenAI-compatible chat endpoint).
//
//   const llm = makeLlm("http://localhost:8080/v1", "my-model");   // or fromEnv()
//   const reply = await llm([{ role: "user", content: "Say hi" }]);
//   console.log(reply.message.content);
//
// reply = {message, usage or null, finish_reason, reasoning}; normalise() repairs the ways
// local servers differ. Uses the global fetch (Node 18+), no dependencies.
// Independent reference code. Not the source of any product.

export type ToolCall = { id: string; type: "function"; function: { name: string; arguments: string } };
export type Message = { role: string; content: string; tool_calls?: ToolCall[]; tool_call_id?: string };
export type Tool = { type: "function"; function: { name: string; description?: string; parameters?: unknown } };
export type Reply = {
  message: Message;
  usage: { prompt_tokens: number; completion_tokens: number } | null;
  finish_reason: string;
  reasoning: string;
};
export type LLM = (messages: Message[], tools?: Tool[] | null) => Promise<Reply>;
export type LlmOptions = { temperature?: number; maxTokens?: number | null; timeout?: number }; // timeout in seconds
type Json = any; // rule: allow R8 because server data is untrusted JSON, passed through or checked field by field
const MAX_BYTES = 10_000_000; // the largest reply body read, 10 MB

export class LLMError extends Error {}

export function makeLlm(baseUrl: string, model: string, apiKey: string = "", options: LlmOptions = {}): LLM {
  const temperature = options.temperature ?? 0;
  const maxTokens = options.maxTokens ?? null;
  const timeout = options.timeout ?? 600;
  const url = baseUrl.replace(/\/+$/, "") + "/chat/completions";
  const counter = { calls: 0 }; // numbers invented tool-call ids, across calls

  return async function llm(messages: Message[], tools?: Tool[] | null): Promise<Reply> {
    const body: Record<string, unknown> = { model, messages, temperature, stream: false };
    if (maxTokens !== null) body.max_tokens = maxTokens;
    if (tools && tools.length > 0) body.tools = tools;
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    if (apiKey) headers["Authorization"] = "Bearer " + apiKey;
    let response: Response;
    let text: string;
    try {
      const signal = AbortSignal.timeout(timeout * 1000);
      response = await fetch(url, { method: "POST", headers, body: JSON.stringify(body), signal });
      text = await readCapped(response, url);
    } catch (e) {
      if (e instanceof LLMError) throw e;
      const err = e as Error;
      throw new LLMError("cannot reach " + url + ": " + (err.cause instanceof Error ? err.cause.message : err.message));
    }
    if (!response.ok) {
      throw new LLMError("HTTP " + response.status + ": " + Array.from(text).slice(0, 500).join(""));
    }
    let data: Json;
    try {
      data = JSON.parse(text);
    } catch {
      throw new LLMError("the response from " + url + " is not JSON"); // parser details differ by language
    }
    return normalise(data, counter);
  };
}

// The body as text, refused past MAX_BYTES so a misbehaving server cannot fill memory.
async function readCapped(response: Response, url: string): Promise<string> {
  if (!response.body) return "";
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let size = 0;
  let text = "";
  while (size <= MAX_BYTES) {
    const chunk = await reader.read();
    if (chunk.done) return text + decoder.decode();
    size += chunk.value.length;
    text += decoder.decode(chunk.value, { stream: true });
  }
  await reader.cancel();
  throw new LLMError("the response from " + url + " is over 10 MB");
}

// LLM_BASE_URL, LLM_MODEL, LLM_API_KEY, LLM_MAX_TOKENS (not a whole number: no limit).
export function fromEnv(): LLM {
  const env = process.env;
  const maxTokens = (env.LLM_MAX_TOKENS ?? "").trim();
  return makeLlm(env.LLM_BASE_URL ?? "http://localhost:8080/v1", env.LLM_MODEL ?? "local", env.LLM_API_KEY ?? "", {
    maxTokens: /^[0-9]+$/.test(maxTokens) ? parseInt(maxTokens, 10) : null,
  });
}

export function normalise(data: Json, counter: { calls: number }): Reply {
  // 1. Take the first choice; content and reasoning must be strings.
  const choices = (data && data.choices) || [];
  if (choices.length === 0) throw new LLMError("response has no choices");
  const choice = choices[0];
  const raw = choice.message || {};
  let content: string = typeof raw.content === "string" ? raw.content : "";
  let reasoning = raw.reasoning_content || raw.reasoning || "";
  if (typeof reasoning !== "string") reasoning = "";

  // 2. Thinking text leaked into the answer: move it to reasoning unless the server gave one.
  const stripped = stripThink(content);
  content = stripped.content;
  reasoning = reasoning || stripped.thinking;

  // 3. The server could not parse a tool call and left it in the text: recover it.
  let calls: Json[] = raw.tool_calls || [];
  if (calls.length === 0) ({ content, calls } = extractTextToolCalls(content));

  // 4. Repair each call: arguments as a JSON string, an id the tool result can point at.
  const toolCalls: ToolCall[] = [];
  for (const call of calls) {
    const fn = call.function || {};
    let args = fn.arguments;
    if (args === null || args === undefined) args = "{}";
    else if (typeof args !== "string") args = JSON.stringify(args); // sent as an object
    let callId = call.id;
    if (!callId) callId = "call_" + ++counter.calls;
    toolCalls.push({ id: callId, type: "function", function: { name: fn.name || "", arguments: args } });
  }

  // 5. Some servers say "stop" after a tool call. "length" is kept: the last call may be cut off.
  const message: Message = { role: "assistant", content };
  let finishReason: string = choice.finish_reason || "stop";
  if (toolCalls.length > 0) {
    message.tool_calls = toolCalls;
    if (finishReason !== "length") finishReason = "tool_calls";
  }

  // 6. Usage only when the server reports an integer prompt_tokens.
  const u = data.usage;
  const usage = u && typeof u === "object" && Number.isInteger(u.prompt_tokens)
    ? { prompt_tokens: u.prompt_tokens, completion_tokens: u.completion_tokens || 0 }
    : null;
  return { message, usage, finish_reason: finishReason, reasoning };
}

// Remove every <think>...</think>; returns the clean content and the thinking text. 7 and 8 are the tag lengths.
export function stripThink(content: string): { content: string; thinking: string } {
  const thinking: string[] = [];
  let end: number;
  // rule: allow R2 because each turn removes a tag, so the text shrinks
  while ((end = content.indexOf("</think>")) >= 0) {
    const start = content.indexOf("<think>");
    if (start >= 0 && start < end) {
      thinking.push(content.slice(start + 7, end));
      content = content.slice(0, start) + content.slice(end + 8);
    } else { // closing tag only: the opening tag was part of the prompt
      thinking.push(content.slice(0, end));
      content = content.slice(end + 8);
    }
  }
  if (thinking.length === 0) return { content, thinking: "" };
  return { content: content.trim(), thinking: thinking.map((t) => t.trim()).join("\n") };
}

// Recover tool calls the server left as <tool_call>...</tool_call> text; stop at the first that does not parse.
// A last block with no closing tag runs to the end of the text. 11 and 12 are the tag lengths.
export function extractTextToolCalls(content: string): { content: string; calls: Json[] } {
  const calls: Json[] = [];
  let start: number;
  // rule: allow R2 because each turn removes a tag, so the text shrinks
  while ((start = content.indexOf("<tool_call>")) >= 0) {
    const end = content.indexOf("</tool_call>", start);
    const after = end >= 0 ? end + 12 : content.length;
    const call = parseToolCall(content.slice(start + 11, end >= 0 ? end : after));
    if (call === null) break;
    calls.push(call);
    content = content.slice(0, start) + content.slice(after);
  }
  return { content: calls.length > 0 ? content.trim() : content, calls };
}

// One block as {function: {name, arguments}}, or null. Two forms:
// <function=NAME><parameter=KEY>value</parameter>...</function> (Qwen3), values as strings;
// {"name": ..., "arguments" or "parameters": ...} (JSON; Llama 3 says "parameters").
function parseToolCall(text: string): Json {
  text = text.trim();
  if (text.startsWith("<function=") && text.endsWith("</function>")) {
    const body = text.slice(10, -11);
    const gt = body.indexOf(">");
    const name = gt >= 0 ? body.slice(0, gt) : body;
    let rest = gt >= 0 ? body.slice(gt + 1) : "";
    const args: Record<string, string> = {};
    let p: number;
    // rule: allow R2 because each turn removes a tag, so the text shrinks
    while ((p = rest.indexOf("<parameter=")) >= 0) {
      const q = rest.indexOf(">", p);
      const r = q >= 0 ? rest.indexOf("</parameter>", q) : -1;
      if (r < 0) return null;
      args[rest.slice(p + 11, q)] = rest.slice(q + 1, r).replace(/^\n/, "").replace(/\n$/, "");
      rest = rest.slice(r + 12);
    }
    return name ? { function: { name, arguments: args } } : null;
  }
  let parsed: Json;
  try {
    parsed = JSON.parse(text);
  } catch {
    return null;
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed) || typeof parsed.name !== "string") return null;
  return { function: { name: parsed.name, arguments: "arguments" in parsed ? parsed.arguments : parsed.parameters } };
}
