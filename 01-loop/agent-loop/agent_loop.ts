// agent_loop - call the model, run the tools it asks for, repeat until it is done.
//
//   const out = await agentLoop(messages, llm, tools, runTools, { maxTurns: 20 });
//   console.log(out.stop_reason, out.messages[out.messages.length - 1].content);
//   messages = out.messages;            // always valid to send to a model again
//
// llm(messages, tools) => Promise<{message, finish_reason}>. runTools(assistantMessage) => one tool message per call.
// beforeTurn(messages) => messages runs before every model call. Returns {messages, stop_reason, turns}.
// Independent reference code. Not the source of any product.

type ToolCall = { id: string; type: "function"; function: { name: string; arguments: string } };
type Message = { role: string; content: string; tool_calls?: ToolCall[]; tool_call_id?: string };
type Tool = { type: "function"; function: { name: string; description?: string; parameters?: unknown } };
type Reply = { message: Message; finish_reason?: string };
type LLM = (messages: Message[], tools?: Tool[] | null) => Promise<Reply>;
type RunTools = (message: Message) => Message[] | Promise<Message[]>;
type BeforeTurn = (messages: Message[]) => Message[] | Promise<Message[]>;
export type LoopResult = { messages: Message[]; stop_reason: string; turns: number; error?: string };

const REPEAT_NOTE =
  "Not run: you made this exact call in your previous turn and its result is above. " +
  "Use that result, try something different, or give your final answer.";
const STUCK_NOTE = "Not run: the same call was repeated again, so the loop stopped.";
const EMPTY_NUDGE = "Your last reply was empty. Continue the task, or give your final answer.";
const RUNNER_FAILED = "Not run: the tool runner failed: ";

export async function agentLoop(
  messages: Message[],
  llm: LLM,
  tools: Tool[],
  runTools: RunTools,
  options: { maxTurns?: number; beforeTurn?: BeforeTurn } = {},
): Promise<LoopResult> {
  const maxTurns = options.maxTurns ?? 20;
  let convo = [...messages];
  let turns = 0;
  let lastCalls: string | null = null; // the previous turn's (name, arguments) pairs, as JSON
  let repeats = 0; // how many turns in a row repeated the turn before
  let saved: Message[] | null = null; // the conversation before an empty-reply nudge, while one is pending

  // 1. Stop before calling the model if the turn budget is spent.
  while (turns < maxTurns) {
    if (options.beforeTurn) convo = [...(await options.beforeTurn(convo))];

    // 2. Call the model. Its errors propagate: the caller still has its own messages.
    const reply = await llm(convo, tools.length > 0 ? tools : null);
    turns += 1;
    const message = reply.message;
    const calls = message.tool_calls ?? [];
    const content = message.content || "";

    // 3. Cut off by the output limit: the call arguments are likely incomplete, so keep only the text.
    if (reply.finish_reason === "length") {
      return finish([...convo, { role: "assistant", content }], "length", turns);
    }

    // 4. Empty reply (often a thinking model that put everything into its reasoning).
    //    Nudge once; on a second empty reply stop and drop the nudge again.
    if (calls.length === 0 && !content.trim()) {
      if (saved !== null) return finish(saved, "empty", turns);
      saved = convo;
      convo = withNudge(convo);
      continue;
    }
    saved = null;

    // 5. No tool calls: this is the final answer.
    convo.push(message);
    if (calls.length === 0) return finish(convo, "done", turns);

    // 6. The same calls as last turn: answer with a note instead of running them; stop on the second repeat.
    const signature = JSON.stringify(calls.map((c) => [c.function.name, c.function.arguments]));
    repeats = signature === lastCalls ? repeats + 1 : 0;
    lastCalls = signature;
    if (repeats === 2) return finish([...convo, ...notesFor(calls, STUCK_NOTE)], "stuck", turns);
    if (repeats === 1) {
      convo.push(...notesFor(calls, REPEAT_NOTE));
      continue;
    }

    // 7. Run the tools. If the runner fails, answer every call with the error so the conversation stays valid.
    const [results, error] = await runChecked(runTools, message, calls);
    if (error !== null) {
      return toolFailed(convo, calls, error, turns);
    }
    convo.push(...results);
  }

  return finish(convo, "max_turns", turns);
}

function finish(convo: Message[], stopReason: string, turns: number): LoopResult {
  return { messages: convo, stop_reason: stopReason, turns };
}

// One tool result per call, so every call has its answer.
function notesFor(calls: ToolCall[], text: string): Message[] {
  return calls.map((c) => ({ role: "tool", tool_call_id: c.id, content: text }));
}

// Some chat templates reject two user messages in a row, so extend a last user message.
function withNudge(convo: Message[]): Message[] {
  const last = convo[convo.length - 1];
  if (last && last.role === "user") {
    return [...convo.slice(0, -1), { ...last, content: (last.content || "") + "\n\n" + EMPTY_NUDGE }];
  }
  return [...convo, { role: "user", content: EMPTY_NUDGE }];
}

// Returns [results, null], or [[], error text] if the runner threw or returned the wrong number of results.
type Checked = [Message[], string | null];
async function runChecked(runTools: RunTools, message: Message, calls: ToolCall[]): Promise<Checked> {
  let results: Message[];
  try {
    results = [...(await runTools(message))];
  } catch (e) {
    return [[], e instanceof Error ? e.message : String(e)];
  }
  if (results.length !== calls.length) {
    const got = results.length + ", expected " + calls.length;
    return [[], "agent_loop: run_tools must return one tool message per tool call (got " + got + ")"];
  }
  return [results, null];
}

// The runner failed: answer every call with the error, so the conversation stays valid.
function toolFailed(convo: Message[], calls: ToolCall[], error: string, turns: number): LoopResult {
  return { ...finish([...convo, ...notesFor(calls, RUNNER_FAILED + error)], "tool_error", turns), error };
}
