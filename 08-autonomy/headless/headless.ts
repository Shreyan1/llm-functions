// headless - run one agent task with no person present: refuse what needs approval, enforce limits, report as JSON.
//
//   const runAgent = (m, llm, run) => agentLoop(m, llm, tools, run, { maxTurns: 1000 });
//   const out = await headless(messages, runAgent, llm, runTools, permission, () => performance.now() / 1000);
//   console.log(JSON.stringify(out)); process.exit(out.exit_code);
//
// runAgent(messages, llm, runTools) => {stop_reason, ...}. permission(name, arguments) => "allow" | "ask" | "deny".
// Returns {status, exit_code, final, turns, seconds, refused, error}. onEvent(event) gets each event.
// Independent reference code. Not the source of any product.

type ToolCall = { id: string; type: "function"; function: { name: string; arguments: string } };
type Message = { role: string; content: string; tool_calls?: ToolCall[]; tool_call_id?: string };
type Tool = { type: "function"; function: { name: string; description?: string; parameters?: unknown } };
type Reply = { message: Message; finish_reason?: string };
type LLM = (messages: Message[], tools?: Tool[] | null) => Promise<Reply>;
type RunTools = (message: Message) => Message[] | Promise<Message[]>;
type AgentResult = { stop_reason?: unknown; error?: unknown };
type RunAgent = (messages: Message[], llm: LLM, runTools: RunTools) => Promise<unknown>;
type Permission = (name: string, argumentsText: string) => string | Promise<string>;
type Refused = { name: string; arguments: string; decision: string };
type State = { turns: number; stop: string | null; final: string; refused: Refused[]; inARow: number };
type Emit = (event: Record<string, unknown>) => void;
export type Report = {
  status: string;
  exit_code: number;
  final: string;
  turns: number;
  seconds: number;
  refused: Refused[];
  error: string | null;
};
export type HeadlessOptions = {
  maxTurns?: number;
  maxSeconds?: number;
  maxRefusals?: number;
  onEvent?: Emit;
};

// The exit code for each status. 2 is left out because shells and argument parsers use it for bad usage.
const EXIT_CODES: Readonly<Record<string, number>> = {
  done: 0,
  error: 1,
  max_turns: 3,
  timeout: 4,
  blocked: 5,
  incomplete: 6,
} as const;
const STOP_TEXT: Readonly<Record<string, string>> = {
  max_turns: "the turn limit was reached",
  timeout: "the time limit was reached",
  blocked: "too many tool calls in a row were refused",
} as const;
const ASK_REFUSAL =
  "Not run: this call needs a person's approval, and no one is present to give it in this " +
  "unattended run. Do not ask again. Try another way that needs no approval, " +
  "or finish with what you have.";
const DENY_REFUSAL = "Not run: this call is not allowed in this run. Try another way, or finish with what you have.";
const MAX_EVENT_CHARS = 200; // text and arguments in events and in the refused list are cut to this many characters

export async function headless(
  messages: Message[],
  runAgent: RunAgent,
  llm: LLM,
  runTools: RunTools,
  permission: Permission,
  clock: () => number,
  options: HeadlessOptions = {},
): Promise<Report> {
  const { maxTurns = 50, maxSeconds = 600, maxRefusals = 3 } = options;
  // 1. Reject arguments that would give a wrong result.
  if (messages.length === 0) throw new Error("headless: messages must not be empty");
  if (maxTurns < 1 || maxSeconds <= 0 || maxRefusals < 1) {
    throw new Error("headless: max_turns, max_seconds and max_refusals must be positive");
  }
  const emit = options.onEvent ?? (() => {});
  const start = clock();
  const state: State = { turns: 0, stop: null, final: "", refused: [], inARow: 0 };

  // 2. The model as the agent sees it: the limits are checked before every call, and each turn is an event.
  const guardedLlm: LLM = async (convo, tools) => {
    const elapsed = clock() - start;
    if (state.stop === null && state.turns >= maxTurns) state.stop = "max_turns";
    if (state.stop === null && elapsed >= maxSeconds) state.stop = "timeout";
    if (state.stop !== null) throw new Error("headless: stopped (" + state.stop + ")");
    const reply = await llm(convo, tools);
    state.turns += 1;
    const text = reply.message.content || "";
    if (text.trim()) state.final = text;
    const calls = (reply.message.tool_calls ?? []).length;
    emit({ type: "turn", turn: state.turns, seconds: Math.floor(elapsed), text: clip(text), tool_calls: calls,
      finish_reason: reply.finish_reason ?? null });
    return reply;
  };

  // 3. The tool runner as the agent sees it: "ask" and "deny" become refusals the model can read.
  const guardedTools = (message: Message) => answerCalls(message, permission, runTools, state, maxRefusals, emit);

  // 4. Run the agent. An error from the model or the agent ends the run; it does not escape.
  let out: unknown = null;
  let error: string | null = null;
  try {
    out = await runAgent([...messages], guardedLlm, guardedTools);
  } catch (e) {
    error = e instanceof Error ? e.message : String(e);
  }

  // 5. Decide the status: a limit first, then an error, then what the agent reported.
  const [status, why] = decide(state.stop, out, error);

  // 6. One machine-readable report, also sent as the last event.
  const report: Report = { status, exit_code: EXIT_CODES[status], final: state.final, turns: state.turns,
    seconds: Math.floor(clock() - start), refused: state.refused, error: why };
  emit({ type: "result", ...report });
  return report;
}

// Asks permission for each call, runs the allowed ones, and answers every call in the order it was made.
async function answerCalls(
  message: Message,
  permission: Permission,
  runTools: RunTools,
  state: State,
  maxRefusals: number,
  emit: Emit,
): Promise<Message[]> {
  const allowed: ToolCall[] = [];
  const answers: (Message | null)[] = [];
  for (const call of message.tool_calls ?? []) {
    const { name, arguments: argumentsText } = call.function;
    let decision = await permission(name, argumentsText);
    if (decision !== "allow" && decision !== "ask") decision = "deny"; // anything unknown is refused
    emit({ type: "tool", turn: state.turns, name, arguments: clip(argumentsText), decision });
    if (decision === "allow") {
      state.inARow = 0;
      allowed.push(call);
      answers.push(null);
      continue;
    }
    state.inARow += 1;
    state.refused.push({ name, arguments: clip(argumentsText), decision });
    const text = decision === "ask" ? ASK_REFUSAL : DENY_REFUSAL;
    answers.push({ role: "tool", tool_call_id: call.id, content: text });
  }
  if (state.inARow >= maxRefusals) state.stop = "blocked"; // the next model call stops the run
  const results = allowed.length > 0 ? [...(await runTools({ ...message, tool_calls: allowed }))] : [];
  if (results.length !== allowed.length) {
    throw new Error("headless: run_tools must return one tool message per call it is given");
  }
  let next = 0;
  return answers.map((a) => a ?? results[next++]);
}

// Returns [status, error text or null].
function decide(stop: string | null, out: unknown, error: string | null): [string, string | null] {
  if (stop !== null) return [stop, STOP_TEXT[stop]];
  if (error !== null) return ["error", error];
  const result = (typeof out === "object" && out !== null ? out : {}) as AgentResult;
  if (typeof result.stop_reason !== "string") throw new Error('headless: run_agent must return {"stop_reason": str}');
  if (typeof result.error === "string") return ["error", result.error];
  if (result.stop_reason === "done") return ["done", null];
  return ["incomplete", "the agent stopped before finishing (" + result.stop_reason + ")"];
}

function clip(text: string): string {
  const chars = Array.from(text);
  return chars.length <= MAX_EVENT_CHARS ? text : chars.slice(0, MAX_EVENT_CHARS).join("") + "...";
}
