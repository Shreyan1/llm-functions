// subagent - hand a self-contained task to a fresh conversation with its own tools; return only its answer.
//
//   const tools = [...mainTools, subagentTool(helperTools)];      // what the main model sees
//   const out = await subagent(call.function.arguments, llm, helperTools, runTools, { maxTurns: 10 });
//   messages.push({ role: "tool", tool_call_id: call.id, content: out.text });
//
// runTools(assistantMessage) => one tool message per call. Returns {text, stop_reason, turns, messages}.
// Independent reference code. Not the source of any product.

type ToolCall = { id: string; type: "function"; function: { name: string; arguments: string } };
type Message = { role: string; content: string; tool_calls?: ToolCall[]; tool_call_id?: string };
type Tool = { type: "function"; function: { name: string; description?: string; parameters?: unknown } };
type Reply = { message: Message; finish_reason?: string };
type LLM = (messages: Message[], tools?: Tool[] | null) => Promise<Reply>;
type RunTools = (message: Message) => Message[] | Promise<Message[]>;
export type SubagentResult = { text: string; stop_reason: string; turns: number; messages: Message[] };

const NAME = "subagent";
export const SYSTEM =
  "You are a helper working on one task for another AI assistant. You cannot see its conversation " +
  "and you cannot ask it or the user anything, so work from the task and your tools alone. " +
  "When you are done, reply with your final answer as plain text and call no more tools. " +
  "That reply is all the other assistant will see, so include every fact it needs, such as file paths, " +
  "names, numbers and what you could not find. Keep it under 300 words.";
const WRAP_UP =
  "You have reached your turn limit and have no tools left. Reply now with your final answer: " +
  "what you found, and what is still unknown.";
const REPEAT_NOTE =
  "Not run: you made this exact call in your previous turn and its result is above. " +
  "Use that result, try something different, or give your final answer.";
const STUCK_NOTE = "Not run: the same call was repeated again, so the loop stopped.";
const EMPTY_NUDGE = "Your last reply was empty. Continue the task, or give your final answer.";
const RUNNER_FAILED = "Not run: the tool runner failed: ";
const NO_NESTING = "Not run: a subagent cannot start another subagent. Do the work yourself with the tools you have.";
const TASK_NAMES = ["task", "prompt", "message", "description"] as const; // what other tools call the task
const BAD_ARGUMENTS =
  'subagent: the arguments must be a JSON object with a "task" string saying what to do, ' +
  'such as {"task": "Find where the port is set and report the file and line."}';
const PARTIAL = "[The subagent ran out of turns, so this answer may be incomplete.]\n\n";
const CUT_OFF = "[The subagent's answer was cut off at its output limit.]\n\n";
const NO_ANSWER = "The subagent stopped without an answer because ";
const WHY = { // why a subagent gave no answer
  max_turns: "it reached its turn limit",
  length: "its reply was cut off at its output limit",
  empty: "it gave two empty replies in a row",
  stuck: "it repeated the same tool call three turns running",
  tool_error: "its tool runner failed: ",
} as const;
type Stop = keyof typeof WHY | "done";

export function subagentTool(tools: Tool[]): Tool {
  const names = tools.map((t) => t.function.name).filter((n) => n !== NAME).join(", ") || "none";
  const description =
    "Hand a self-contained task to a helper that starts fresh: it cannot see this conversation. " +
    "Use it for searches and investigations whose output you do not need to read in full. " +
    "Write the task so it can be done without this conversation: what to find or do, which files " +
    "or names matter, and what to report back. You get only the helper's final answer. " +
    "The helper cannot start helpers of its own. Its tools: " + names + ".";
  const task = { type: "string", description: "The whole task, with everything the helper needs." };
  const parameters = { type: "object", properties: { task }, required: ["task"] };
  return { type: "function", function: { name: NAME, description, parameters } };
}

export async function subagent(
  argumentsText: string,
  llm: LLM,
  tools: Tool[],
  runTools: RunTools,
  options: { system?: string; maxTurns?: number; maxAnswerChars?: number } = {},
): Promise<SubagentResult> {
  const maxTurns = options.maxTurns ?? 10;
  const cap = options.maxAnswerChars ?? 4000;
  if (maxTurns < 1) throw new Error("subagent: max_turns must be 1 or more");
  if (cap < 1) throw new Error("subagent: max_answer_chars must be 1 or more");
  // 1. Read the task. A bad call is the main model's mistake, so the reply tells it how to fix it.
  const task = readTask(argumentsText);
  if (!task) return { text: BAD_ARGUMENTS, stop_reason: "bad_arguments", turns: 0, messages: [] };

  // 2. A fresh conversation: no parent history, and no subagent tool, so it cannot start another.
  const own = tools.filter((t) => t.function.name !== NAME);
  const convo: Message[] = [{ role: "system", content: options.system ?? SYSTEM }, { role: "user", content: task }];
  return runLoop(convo, llm, own, runTools, maxTurns, cap);
}

async function runLoop(
  start: Message[], llm: LLM, tools: Tool[], runTools: RunTools, maxTurns: number, cap: number,
): Promise<SubagentResult> {
  const names = tools.map((t) => t.function.name);
  let convo = start;
  let turns = 0;
  let lastCalls: string | null = null; // the previous turn's (name, arguments) pairs, as JSON
  let repeats = 0;
  let saved: Message[] | null = null; // the conversation before an empty-reply nudge, while one is pending
  // 3. The loop of 01-loop/agent-loop, one model call per turn, keeping the last turn for step 6.
  while (turns < maxTurns - 1) {
    const reply = await llm(convo, tools.length > 0 ? tools : null);
    turns += 1;
    const message = reply.message;
    const calls = message.tool_calls ?? [];
    const content = (message.content || "").trim();
    if (reply.finish_reason === "length") { // calls may be cut in half, so keep only the text
      return finish([...convo, { role: "assistant", content }], "length", turns, content, cap);
    }
    if (calls.length === 0 && !content) { // nudge once; on a second empty reply, stop and drop the nudge
      if (saved !== null) return finish(saved, "empty", turns, "", cap);
      saved = convo;
      convo = withUserNote(convo, EMPTY_NUDGE);
      continue;
    }
    saved = null;
    convo = [...convo, message];
    if (calls.length === 0) return finish(convo, "done", turns, content, cap);

    // 4. The same calls as last turn: a note instead of running them; stop on the second repeat.
    const signature = JSON.stringify(calls.map((c) => [c.function.name, c.function.arguments]));
    repeats = signature === lastCalls ? repeats + 1 : 0;
    lastCalls = signature;
    if (repeats === 2) return finish([...convo, ...notesFor(calls, STUCK_NOTE)], "stuck", turns, "", cap);
    if (repeats === 1) {
      convo = [...convo, ...notesFor(calls, REPEAT_NOTE)];
      continue;
    }

    // 5. Run only the tools this subagent was given; answer any other call with a note.
    const [results, error] = await runAllowed(runTools, message, calls, names);
    if (error !== null) {
      return finish([...convo, ...notesFor(calls, RUNNER_FAILED + error)], "tool_error", turns, "", cap, error);
    }
    convo = [...convo, ...results];
  }

  return lastTurn(convo, llm, turns, cap);
}

// 6. The last turn has no tools, so the model must answer. After some work, say why.
async function lastTurn(start: Message[], llm: LLM, turns: number, cap: number): Promise<SubagentResult> {
  const convo = turns > 0 ? withUserNote(start, WRAP_UP) : start;
  const reply = await llm(convo, null);
  const content = (reply.message.content || "").trim(); // a call made without tools is never run
  const stopReason = reply.finish_reason === "length" ? "length" : turns === 0 && content ? "done" : "max_turns";
  return finish([...convo, { role: "assistant", content }], stopReason, turns + 1, content, cap);
}

// The task text, or "" when there is none. Small models often use another tool's name for it.
function readTask(argumentsText: string): string {
  let args: unknown;
  try {
    args = JSON.parse(argumentsText);
  } catch {
    return "";
  }
  if (typeof args !== "object" || args === null || Array.isArray(args)) return "";
  const values = args as Record<string, unknown>;
  for (const name of TASK_NAMES) {
    const value = values[name];
    if (typeof value === "string" && value.trim()) return value.trim();
  }
  return "";
}

// The text for the main model: the answer (clipped, marked if partial), or why there is none.
function finish(
  convo: Message[], stopReason: Stop, turns: number, answer: string, cap: number, error = "",
): SubagentResult {
  if (!answer) {
    const why = stopReason === "done" ? "" : WHY[stopReason];
    const text = NO_ANSWER + why + error + ". Do the task another way, or hand over a smaller one.";
    return { text, stop_reason: stopReason, turns, messages: convo };
  }
  const chars = Array.from(answer);
  if (chars.length > cap) { // the answer goes into the main conversation, so its size is bounded
    answer = chars.slice(0, cap).join("") + "\n[... " + (chars.length - cap) + " more characters not shown]";
  }
  const mark = stopReason === "max_turns" ? PARTIAL : stopReason === "length" ? CUT_OFF : "";
  return { text: mark + answer, stop_reason: stopReason, turns, messages: convo };
}

// One tool result per call, so every call has its answer.
function notesFor(calls: ToolCall[], text: string): Message[] {
  return calls.map((c) => ({ role: "tool", tool_call_id: c.id, content: text }));
}

// Some chat templates reject two user messages in a row, so extend a last user message.
function withUserNote(convo: Message[], note: string): Message[] {
  const last = convo[convo.length - 1];
  if (last.role === "user") return [...convo.slice(0, -1), { ...last, content: last.content + "\n\n" + note }];
  return [...convo, { role: "user", content: note }];
}

// Results in call order, or [[], error text] if the runner threw or returned the wrong number.
type Checked = [Message[], string | null];
async function runAllowed(runTools: RunTools, message: Message, calls: ToolCall[], names: string[]): Promise<Checked> {
  const allowed = calls.filter((c) => names.includes(c.function.name));
  let results: Message[] = [];
  if (allowed.length > 0) {
    try {
      results = [...(await runTools({ ...message, tool_calls: allowed }))];
    } catch (e) {
      return [[], e instanceof Error ? e.message : String(e)];
    }
    if (results.length !== allowed.length) {
      const got = results.length + ", expected " + allowed.length;
      return [[], "subagent: run_tools must return one tool message per tool call (got " + got + ")"];
    }
  }
  let next = 0;
  const out = calls.map((c): Message => {
    if (!names.includes(c.function.name)) return { role: "tool", tool_call_id: c.id, content: notAvailable(c, names) };
    next += 1;
    return results[next - 1];
  });
  return [out, null];
}

function notAvailable(call: ToolCall, names: string[]): string {
  if (call.function.name === NAME) return NO_NESTING;
  return "Not run: there is no tool named " + call.function.name + " here. Tools you can use: " +
    (names.join(", ") || "none") + ".";
}
