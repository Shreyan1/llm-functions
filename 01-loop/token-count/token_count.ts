// token_count: estimate how full the context window is, without a tokenizer.
//   let used = countTokens(messages, tools);                   // integer estimate
//   const report = contextReport(messages, tools, 16000);      // breakdown by kind
//   const ratio = calibrate(used, reply.usage.prompt_tokens);  // per-mille, clamped to 500..2000
//   used = countTokens(messages, tools, ratio);                // corrected estimate
// Text costs ceil(utf8_bytes / 4); each message adds 4. Nothing here calls a model.
// usageMessages: how many messages the request that produced `usage` held (0 = not given).
// Independent reference code. Not the source of any product.

type ToolCall = { id?: string; function?: { name?: string; arguments?: string } };
type Message = { role?: string; content?: string; tool_calls?: ToolCall[]; tool_call_id?: string };
type Usage = { prompt_tokens?: number | null } | null;
type Largest = { index: number; role: string; tokens: number };

const encoder = new TextEncoder();

export function countTokens(messages: Message[], tools: unknown[] | null = null, calibration: number | null = null) {
  checkCalibration(calibration);
  // 1. Tool definitions, then 2. every message, each part scaled on its own
  let total = scale(toolsTokens(tools), calibration);
  for (const message of messages) {
    const [own, calls] = messageTokens(message);
    total += scale(own + calls, calibration);
  }
  return total;
}

export function contextReport(
  messages: Message[],
  tools: unknown[] | null,
  contextWindow: number,
  usage: Usage = null,
  calibration: number | null = null,
  usageMessages = 0,
) {
  if (!Number.isInteger(contextWindow) || contextWindow <= 0) {
    throw new Error("token_count: context_window must be a positive integer");
  }
  checkCalibration(calibration);

  // 1. Raw estimate of every part, counted once
  const toolsRaw = toolsTokens(tools);
  const raw = messages.map(messageTokens);

  // 2. A server-reported prompt size beats any estimate and any calibration argument.
  //    It covers the first n messages; a larger count is stale and ignored.
  const n = usageMessages || messages.length;
  let reported: number | null = null;
  const promptTokens = usage?.prompt_tokens;
  if (Number.isInteger(promptTokens) && (promptTokens as number) > 0 && n <= messages.length) {
    reported = promptTokens as number;
    const seen = raw.slice(0, n).reduce((sum, [own, calls]) => sum + own + calls, toolsRaw);
    calibration = seen > 0 ? calibrate(seen, reported) : null;
  }

  // 3. Add each message to its kind; tool calls move out of the assistant message
  const kinds: Record<string, number> = {
    system: 0, tools: scale(toolsRaw, calibration), user: 0, assistant: 0, tool_calls: 0, tool_results: 0,
  };
  const kindOf: Record<string, string> = { system: "system", assistant: "assistant", tool: "tool_results" };
  const sizes: Largest[] = [];
  messages.forEach((message, index) => {
    const [own, calls] = raw[index];
    const size = scale(own + calls, calibration);
    const callsSize = scale(calls, calibration);
    kinds[kindOf[message.role ?? ""] ?? "user"] += size - callsSize; // any other role counts as user
    kinds.tool_calls += callsSize;
    sizes.push({ index, role: message.role ?? "", tokens: size });
  });

  // 4. Totals: reported plus the estimate of later messages. Free never goes below 0.
  const total =
    reported === null
      ? Object.values(kinds).reduce((sum, k) => sum + k, 0)
      : raw.slice(n).reduce((sum, [own, calls]) => sum + scale(own + calls, calibration), reported);
  const free = Math.max(0, contextWindow - total);
  const percent = Math.floor((total * 100) / contextWindow);

  // 5. Three largest messages, biggest first, ties by lower index
  sizes.sort((a, b) => b.tokens - a.tokens || a.index - b.index);
  const source = reported !== null ? "reported" : "estimated";
  return { ...kinds, total, free, percent, largest: sizes.slice(0, 3), source };
}

export function calibrate(estimated: number, reported: number): number {
  if (!Number.isInteger(estimated) || !Number.isInteger(reported) || estimated <= 0 || reported <= 0) {
    throw new Error("token_count: calibrate needs two positive integers");
  }
  // reported / estimated in per-mille, rounded half up, clamped to 0.5x..2x
  const ratio = Math.floor((reported * 1000 + Math.floor(estimated / 2)) / estimated);
  return Math.max(500, Math.min(2000, ratio));
}

function checkCalibration(calibration: number | null) {
  if (calibration !== null && (!Number.isInteger(calibration) || calibration <= 0)) {
    throw new Error("token_count: calibration must be a positive integer (per-mille)");
  }
}

function scale(tokens: number, calibration: number | null) {
  return calibration === null ? tokens : Math.floor((tokens * calibration + 500) / 1000);
}

function textTokens(value: unknown) {
  return typeof value === "string" ? Math.ceil(encoder.encode(value).length / 4) : 0;
}

function messageTokens(message: Message): [number, number] {
  // [own, calls]: the message itself (4 for role and template markers), and its tool calls
  const own = 4 + textTokens(message.content) + textTokens(message.tool_call_id);
  let calls = 0;
  for (const call of message.tool_calls ?? []) {
    const fn = call.function ?? {};
    calls += textTokens(call.id) + textTokens(fn.name) + textTokens(fn.arguments);
  }
  return [own, calls];
}

function toolsTokens(tools: unknown[] | null) {
  // each definition as compact JSON, counted on its own
  return (tools ?? []).reduce((sum: number, tool) => sum + textTokens(JSON.stringify(tool)), 0);
}
