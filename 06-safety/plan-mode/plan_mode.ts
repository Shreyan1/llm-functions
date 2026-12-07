// plan_mode - keep an agent to read-only research until the user approves its plan.
//
//   let r = planMode({ mode: "planning" }, tools, ["read_file", "grep"]);     // r.tools: read-only + present_plan
//   r = planMode(r.state, tools, ["read_file", "grep"], { call: toolCall });   // each call the model makes
//   r = planMode(r.state, tools, ["read_file", "grep"], { approve: true });    // after action "ask"
//
// Returns {state, tools, action: none|run|reply|ask, message: tool message or null}; inputs unchanged.
// Independent reference code. Not the source of any product.

type Tool = { type: string; function: { name?: unknown; description?: string; parameters?: object } };
type ToolCall = { id?: string; type?: string; function?: { name?: unknown; arguments?: unknown } };
type State = { mode?: string; plan?: string; call_id?: string };
type ToolMessage = { role: "tool"; tool_call_id: string; content: string };
type Result = {
  state: { mode: string; plan: string; call_id: string };
  tools: Tool[];
  action: string;
  message: ToolMessage | null;
};
type Options = { call?: ToolCall | null; approve?: boolean | null; feedback?: string; maxPlanChars?: number };

const PRESENT_PLAN = "present_plan";
const ALIASES = ["present_plan", "exit_plan_mode", "exitplanmode", "submit_plan"] as const; // names learnt elsewhere
const BLANK_START = /^[ \t\r\n]+/; // trimmed from plans and feedback; the same four characters in every language
const BLANK_END = /[ \t\r\n]+$/;
const MODES = ["planning", "review", "normal"] as const;
const PLAN_KEYS = ["plan", "steps", "content", "text"] as const; // "plan" first; the rest are small-model slips
const DESCRIPTION =
  "Present your plan to the user for approval. Plan mode is on, so until the user approves a plan you " +
  "can only use read-only tools. Research first. When you know what to do, call this with the whole plan " +
  "as numbered steps that name the files to change and the commands to run. The user will approve it " +
  "or tell you what to change.";
const BAD_PLAN =
  'present_plan needs the whole plan as text in "plan", such as ' +
  '{"plan": "1. Read config.py\\n2. Add the retry setting\\n3. Run the tests"}.';
const WAITING = "A plan is already waiting for the user's answer, so this one was not presented.";
const PLAN_OFF = "Plan mode is off, so there is nothing to present. Carry on with the task using the tools you have.";
const APPROVED =
  "The user approved your plan. Plan mode is off and all your tools are available again. " +
  "Carry out the plan now, step by step.\n\nApproved plan:\n";
const REJECTED = "The user did not approve the plan. Plan mode is still on, so keep to read-only tools.";
const NO_REASON = " The user gave no reason. Ask the user what to change, or present a better plan.";

export function planMode(
  state: State,
  tools: Tool[],
  readOnly: string[],
  { call = null, approve = null, feedback = "", maxPlanChars = 8000 }: Options = {},
): Result {
  // 1. Check the caller's input: a bad state or tool list would silently give the wrong tools.
  if (maxPlanChars < 1) throw new Error("plan_mode: max_plan_chars must be 1 or more");
  if (call !== null && approve !== null) throw new Error("plan_mode: pass a tool call or an answer, not both");
  let [mode, plan, callId] = readState(state);
  const usable = checkTools(tools, readOnly);
  const allowed = new Set(readOnly);

  // 2. The user's answer to a plan in review becomes the result of its present_plan call.
  let action = "none";
  let content: string | null = null;
  let replyId = call?.id || "";
  if (approve !== null) {
    if (mode !== "review") throw new Error("plan_mode: there is no plan waiting for an answer");
    [mode, replyId] = [approve ? "normal" : "planning", callId];
    content = answerText(approve, plan, trim(feedback));
  }

  // 3. A tool call: present a plan, run a read-only tool, or refuse.
  else if (call !== null) {
    const fn = call.function ?? {};
    const name = typeof fn.name === "string" ? fn.name : "";
    if (isAlias(name)) {
      if (mode === "normal") {
        content = PLAN_OFF; // small models call it again after approval, from habit
      } else if (mode === "review") {
        content = WAITING; // two plans in one message: the first one stands
      } else {
        const [text, problem] = readPlan(fn.arguments, maxPlanChars);
        content = problem;
        if (problem === null) [mode, plan, callId, action] = ["review", text, replyId, "ask"];
      }
    } else if (mode === "normal" || allowed.has(name)) {
      action = "run";
    } else {
      content = refusedText(name, usable);
    }
  }

  // 4. Build the tool result, and the tools for the next request.
  let message: ToolMessage | null = null;
  if (content !== null) {
    action = "reply";
    message = { role: "tool", tool_call_id: replyId, content };
  }
  const next = mode === "normal" ? [...tools] : [...usable, presentPlanDefinition()];
  const newState = { mode, plan, call_id: mode === "review" ? callId : "" };
  return { state: newState, tools: next, action, message };
}

function readState(state: State): [string, string, string] {
  // The mode, the latest plan, and the id of the present_plan call waiting for an answer.
  const [mode, plan, callId] = [state.mode ?? "", state.plan || "", state.call_id || ""];
  const modes: readonly string[] = MODES;
  if (!modes.includes(mode)) throw new Error('plan_mode: state mode must be "planning", "review" or "normal"');
  if (mode === "review" && !callId) {
    throw new Error("plan_mode: a state in review needs the call_id of its present_plan call");
  }
  return [mode, plan, callId];
}

function checkTools(tools: Tool[], readOnly: string[]): Tool[] {
  // The read-only tools, in the order of tools. Every name must be unique, and read_only must name real tools.
  const names = new Set<string>();
  for (const tool of tools) {
    const name = tool.function?.name;
    if (typeof name !== "string" || !name) throw new Error("plan_mode: every tool needs a function name");
    if (isAlias(name)) throw new Error(`plan_mode: the name "${name}" is kept for the plan tool`);
    if (names.has(name)) throw new Error(`plan_mode: two tools are named "${name}"`);
    names.add(name);
  }
  for (const name of readOnly) {
    if (!names.has(name)) throw new Error(`plan_mode: "${name}" in read_only is not in tools`);
  }
  const allowed = new Set(readOnly);
  return tools.filter((tool) => allowed.has(String(tool.function.name)));
}

function answerText(approve: boolean, plan: string, feedback: string): string {
  // The approved plan goes into the conversation, so the model works from the text the user saw.
  if (approve) return APPROVED + plan + (feedback ? "\n\nThe user's notes:\n" + feedback : "");
  const reason = `\n\nThe user's feedback:\n${feedback}\n\nChange the plan to answer it, then call present_plan again.`;
  return REJECTED + (feedback ? reason : NO_REASON);
}

function refusedText(name: string, usable: Tool[]): string {
  // The model's tool name is quoted back, so it is clipped.
  const chars = Array.from(name); // code points, not UTF-16 units
  const shown = chars.length <= 60 ? name : chars.slice(0, 60).join("") + "...";
  const listed = [...usable.map((tool) => String(tool.function.name)), PRESENT_PLAN].join(", ");
  return `Plan mode is on, so "${shown}" was not run. Until the user approves a plan, you can only use these ` +
    `tools: ${listed}. Research with the read-only ones, then call present_plan with your plan.`;
}

function isAlias(name: string): boolean {
  const aliases: readonly string[] = ALIASES;
  return aliases.includes(name.toLowerCase());
}

function trim(text: string): string {
  return text.replace(BLANK_START, "").replace(BLANK_END, "");
}

function readPlan(args: unknown, maxPlanChars: number): [string, string | null] {
  // The plan text, or "" and the reason it cannot be used. "" reads as {}, as some servers send it.
  let parsed: unknown = null;
  try {
    parsed = typeof args === "string" && trim(args) ? JSON.parse(args) : {};
  } catch {
    return ["", BAD_PLAN]; // not JSON: answered with the expected format
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) return ["", BAD_PLAN];
  const obj = parsed as Record<string, unknown>;
  const key = PLAN_KEYS.find((k) => k in obj);
  let value = key === undefined ? null : obj[key];
  if (Array.isArray(value) && value.every((v) => typeof v === "string")) value = value.join("\n"); // a list of lines
  const text = typeof value === "string" ? trim(value) : "";
  if (!text) return ["", BAD_PLAN];
  const length = Array.from(text).length; // code points, not UTF-16 units
  if (length > maxPlanChars) {
    return ["", `The plan is ${length} characters long, but at most ${maxPlanChars} are allowed. ` +
      "Shorten it and call present_plan again."];
  }
  return [text, null];
}

function presentPlanDefinition(): Tool {
  // A fresh definition each call, so a caller can change its own copy safely.
  return {
    type: "function",
    function: {
      name: PRESENT_PLAN,
      description: DESCRIPTION,
      parameters: {
        type: "object",
        properties: { plan: { type: "string", description: "The whole plan in Markdown, as numbered steps." } },
        required: ["plan"],
      },
    },
  };
}
