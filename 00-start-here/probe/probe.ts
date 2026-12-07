// probe: a quick health check for a new model and server.
//   import { probe } from "./probe.ts";
//   const result = await probe(llm);
//   console.log(result.summary);
// `llm(messages, tools)` is any model function (see 00-start-here/client). Makes five small requests and returns
// { checks: [{ name, ok, detail }], ok, summary }. It never throws: a failed request becomes a failed check.
// Independent reference code. Not the source of any product.

type ToolCall = { id: string; type: "function"; function: { name: string; arguments: string } };
type Message = { role: string; content: string; tool_calls?: ToolCall[]; tool_call_id?: string };
type Tool = { type: "function"; function: { name: string; description?: string; parameters?: unknown } };
type Reply = { message: Message; finish_reason?: string;
  usage: { prompt_tokens?: number; completion_tokens?: number } | null };
type LLM = (messages: Message[], tools?: Tool[] | null) => Promise<Reply>;
type Check = { name: string; ok: boolean; detail: string };
type Verdict = [boolean, string];

const TOOL = "get_stock_count";
const PLAIN_QUESTION = "What is the capital of France? Answer in one word.";
const TOOL_REQUEST = "How many widgets are in stock? Use the get_stock_count tool with item set to widget.";
const TOOL_RESULT = "Units in stock: 7243";
const NO_TOOL_QUESTION = "What is the capital of Italy? Answer in one word.";
const LONG_QUESTION = "Question: what is the vault code? Answer with the number only.";
const FILLER_BYTES = 24000; // about 6,000 estimated tokens
const WORDS = [ // subjects, verbs, objects, places: eight each, for filler that varies
  ["The harbour master", "A travelling surveyor", "The night baker", "Our new librarian",
    "The old ferryman", "A curious botanist", "The village clockmaker", "A retired pilot"],
  ["counted", "painted", "repaired", "measured", "carried", "sketched", "polished", "weighed"],
  ["twelve copper lanterns", "a stack of faded maps", "three crates of green apples", "the broken weather vane",
    "a ledger of tide tables", "seven wooden stools", "a bundle of dry reeds", "the long iron gate"],
  ["beside the quiet canal", "before the morning market", "under the stone bridge", "behind the grain store",
    "along the northern road", "inside the empty chapel", "across the salt marsh", "near the lighthouse stairs"],
] as const;
// Said when an empty reply stopped at the output limit (a thinking model that used all of it on thinking).
const CUT_OFF =
  "The reply was empty at the output limit, probably used up by thinking: raise the limit or turn thinking off.";
const SETTING = "llama-server option -c, Ollama OLLAMA_CONTEXT_LENGTH, LM Studio's context length at model load";
// Failed warnings do not change `ok`: an agent can estimate token counts and survives a needless tool call.
const WARNINGS: Readonly<Record<string, string>> = Object.freeze({
  reports_usage: "no token counts, so context tracking will rely on estimates",
  answers_without_tools_when_not_needed: "the model may call tools when none is needed",
});

export async function probe(llm: LLM): Promise<{ checks: Check[]; ok: boolean; summary: string }> {
  const checks: Check[] = [], tools = makeTools();
  // 1. replies: a plain question gets a non-empty text answer.
  const reply1 = await run(llm, checks, "replies", [user(PLAIN_QUESTION)], null, (r) => textOf(r)
    ? [true, "The model answered a plain question (" + Array.from(textOf(r)).length + " characters)."]
    : empty(r, "The reply was empty, so check the model name and the server's chat template."));

  // 2. reports_usage: the reply carried token counts. Reads reply 1, so it makes no request.
  if (reply1 === null) {
    add(checks, "reports_usage", false, "skipped: the first request failed, so there is no reply to inspect.");
  } else if (reply1.usage?.prompt_tokens !== undefined && reply1.usage.completion_tokens !== undefined) {
    add(checks, "reports_usage", true, "The reply included token counts (" + reply1.usage.prompt_tokens +
      " prompt, " + reply1.usage.completion_tokens + " completion).");
  } else {
    add(checks, "reports_usage", false,
      "The reply had no token counts, so context tracking will rely on estimates.");
  }

  // 3. calls_a_tool: given one tool and a request that needs it, the reply calls that tool.
  const reply3 = await run(llm, checks, "calls_a_tool", [user(TOOL_REQUEST)], tools, judgeCall);
  const call = reply3 ? callsOf(reply3).find((c) => c.function.name === TOOL) : undefined;

  // 4. arguments_are_valid: the call's arguments are a JSON object with item = widget.
  // 5. uses_tool_result: answer with a value the model cannot guess; the final answer must contain it.
  if (!call || !reply3) {
    add(checks, "arguments_are_valid", false, "skipped: calls_a_tool failed, so there are no arguments to check.");
    add(checks, "uses_tool_result", false, "skipped: calls_a_tool failed, so there is no tool call to answer.");
  } else {
    add(checks, "arguments_are_valid", ...checkArguments(call.function.arguments));
    // Send back only the call we answer, so no tool call is left without a result.
    const asked: Message = { role: "assistant", content: reply3.message.content ?? "", tool_calls: [call] };
    const result: Message = { role: "tool", tool_call_id: call.id, content: TOOL_RESULT };
    await run(llm, checks, "uses_tool_result", [user(TOOL_REQUEST), asked, result], tools, judgeResult,
      " (the chat template may reject tool results)");
  }

  // 6. answers_without_tools_when_not_needed: small models that call tools compulsively make poor agents.
  await run(llm, checks, "answers_without_tools_when_not_needed", [user(NO_TOOL_QUESTION)], tools, judgeNoTool);

  // 7. keeps_long_context: a fact at the very start of a long prompt must survive.
  const prompt = "Remember this fact: the vault code is 4821.\n\nHere is some unrelated background text.\n\n" +
    makeFiller() + "\n\n" + LONG_QUESTION;
  const estimate = Math.ceil(new TextEncoder().encode(prompt).length / 4);
  await run(llm, checks, "keeps_long_context", [user(prompt)], null, (r) => judgeContext(r, estimate));

  // 8. Summarise: `ok` means none of the five required checks failed.
  return summarise(checks);
}

async function run(llm: LLM, checks: Check[], name: string, messages: Message[], tools: Tool[] | null,
                   judge: (r: Reply) => Verdict, hint = ""): Promise<Reply | null> {
  let reply: Reply;
  try {
    reply = await llm(messages, tools);
  } catch (e) {
    const text = e instanceof Error ? e.message : String(e);
    add(checks, name, false, "The request failed: " + Array.from(text).slice(0, 300).join("") + hint);
    return null;
  }
  add(checks, name, ...judge(reply));
  return reply;
}

function judgeCall(r: Reply): Verdict {
  const calls = callsOf(r);
  if (calls.some((c) => c.function.name === TOOL)) return [true, "The model called " + TOOL + "."];
  if (calls.length > 0) return [false, "The model called " + calls[0].function.name + " instead of " + TOOL + "."];
  // Local servers differ: some leave an unparsed call in the text, some have no parser enabled.
  return [false, "The model answered in text instead of calling the tool, so the server may not support " +
    "tool calling or the model may not be trained for it."];
}

function judgeResult(r: Reply): Verdict {
  if (callsOf(r).length > 0) return [false, "The model called a tool again instead of answering from the result."];
  return hasNumber(textOf(r), "7243")
    ? [true, "The final answer used the tool result, so the server accepts tool messages."]
    : [false, "The final answer did not contain 7243, so the model ignored the tool result."];
}

function judgeNoTool(r: Reply): Verdict {
  const first = callsOf(r)[0];
  if (first) return [false, "The model called " + first.function.name + " for a question that needs no tool."];
  return textOf(r) ? [true, "The model answered in text without calling a tool."] : empty(r, "The reply was empty.");
}

function judgeContext(r: Reply, estimate: number): Verdict {
  if (hasNumber(textOf(r), "4821")) {
    return [true, "The model remembered a fact from the start of a prompt of about " + estimate + " tokens."];
  }
  const counted = r.usage?.prompt_tokens;
  if (counted !== undefined && counted * 2 < estimate) {
    return [false, "The server counted only " + counted + " prompt tokens for a prompt of about " + estimate +
      ", so it truncated the prompt; raise its context length (" + SETTING + ")."];
  }
  return [false, "The model lost a fact from the start of a prompt of about " + estimate +
    " tokens; the most common cause is a server context length set too low (" + SETTING + ")."];
}

function summarise(checks: Check[]): { checks: Check[]; ok: boolean; summary: string } {
  const failed = checks.filter((c) => !c.ok && !(c.name in WARNINGS));
  const warned = checks.filter((c) => !c.ok && c.name in WARNINGS).map((c) => c.name);
  let summary = "Usable for an agent: every required check passed.";
  if (failed.length > 0) {
    summary = "Not usable for an agent yet: " + failed.length + " of the 5 required checks failed (" +
      failed.map((c) => c.name).join(", ") + "). Fix this first: " + failed[0].detail;
    if (warned.length > 0) summary += " Warnings: " + warned.join(", ") + ".";
  } else if (warned.length > 0) {
    summary = "Usable for an agent, but: " + warned.map((n) => WARNINGS[n]).join("; ") + ".";
  }
  return { checks, ok: failed.length === 0, summary };
}

function checkArguments(args: string): Verdict {
  let parsed: Record<string, unknown>;
  try {
    parsed = JSON.parse(args);
  } catch {
    return [false, "The arguments were not valid JSON."];
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    return [false, "The arguments were JSON but not an object."];
  }
  if (!("item" in parsed)) return [false, "The arguments did not include the required parameter item."];
  const value = parsed["item"];
  if (typeof value !== "string" || value.trim().toLowerCase() !== "widget") {
    return [false, "The item argument was not widget as asked."];
  }
  return [true, "The arguments were a JSON object with item set to widget."];
}

function makeTools(): Tool[] {
  return [{ type: "function", function: { name: TOOL,
    description: "Return how many units of an item are in the warehouse.",
    parameters: { type: "object", required: ["item"],
      properties: { item: { type: "string", description: "The item name, for example widget" } } } } }];
}

function makeFiller(): string {
  // Varied, deterministic ASCII text; the small generator gives the same numbers in every language.
  let state = 1, text = "";
  for (let n = 1; text.length < FILLER_BYTES; n++) {
    const words = WORDS.map((choices) => {
      state = (state * 75 + 74) % 65537;
      return choices[state % 8];
    });
    text += "Entry " + n + ": " + words.join(" ") + "." + (n % 8 === 0 ? "\n\n" : " ");
  }
  return text.trim();
}

// Digits only: a real model answered "7,243" to a result of 7243.
const hasNumber = (answer: string, digits: string) => answer.replace(/[^0-9]/g, "").includes(digits);
const add = (checks: Check[], name: string, ok: boolean, detail: string) => { checks.push({ name, ok, detail }); };
const empty = (r: Reply, otherwise: string): Verdict => [false, r.finish_reason === "length" ? CUT_OFF : otherwise];
const callsOf = (reply: Reply) => reply.message.tool_calls ?? [];
const textOf = (reply: Reply) => (reply.message.content ?? "").trim();
const user = (content: string): Message => ({ role: "user", content });
