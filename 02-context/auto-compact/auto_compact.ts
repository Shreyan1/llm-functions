// auto_compact - before each model call, compact the conversation if it no longer fits.
//
//   const summarise = (m, k) => compact(m, llm, { keepLast: k });   // compact from 02-context/compact
//   const out = await autoCompact(messages, summarise, 16000, { usage: reply.usage, usageMessages: sent });
//   messages = out.messages;                                          // unchanged when out.compacted is false
//
// usageMessages: how many messages the request that produced `usage` held.
// Returns { messages, compacted, tokens_before, tokens_after }; the input is not changed.
// Independent reference code. Not the source of any product.

type ToolCall = { id: string; type: "function"; function: { name: string; arguments: string } };
type Message = { role: string; content: string; tool_calls?: ToolCall[]; tool_call_id?: string };
type Usage = { prompt_tokens: number; completion_tokens?: number };
type CompactFn = (messages: Message[], keepLast: number) => Promise<Message[]>;
type Options = { reserveOutput?: number; triggerTokens?: number | null; usage?: Usage | null; usageMessages?: number };
type Result = { messages: Message[]; compacted: boolean; tokens_before: number; tokens_after: number };

const OVERHEAD = 4; // tokens a chat template adds around each message (role markers)
const CONTINUE = "Continue the task from where you left off.";
const encoder = new TextEncoder();

function estimate(m: Message): number {
  // ceil(UTF-8 bytes / 4) of everything the model reads, plus the overhead.
  let size = encoder.encode(m.content || "").length;
  for (const call of m.tool_calls ?? []) {
    size += encoder.encode(call.function.name).length + encoder.encode(call.function.arguments).length;
  }
  return OVERHEAD + Math.ceil(size / 4);
}

const sum = (xs: number[]): number => xs.reduce((a, b) => a + b, 0);

export async function autoCompact(
  messages: Message[],
  compact: CompactFn,
  contextWindow: number,
  { reserveOutput = 2048, triggerTokens = null, usage = null, usageMessages = 0 }: Options = {},
): Promise<Result> {
  // 1. Trigger: the prompt size above which we compact, 90% of the room by default.
  const room = contextWindow - reserveOutput;
  if (room <= 0) throw new Error("auto_compact: reserve_output must be smaller than context_window");
  const trigger = Math.min(triggerTokens ?? Math.floor((room * 9) / 10), room);

  // 2. Measure. Trust the server's count for the messages it saw, estimate the rest.
  //    `hidden` is what the estimate missed (tool definitions, template, tokenizer).
  const sizes = messages.map(estimate);
  let before = sum(sizes);
  let hidden = 0;
  const reported = usage?.prompt_tokens ?? NaN;
  // More counted messages than we have means the count is stale (compacted since).
  if (Number.isInteger(reported) && usageMessages > 0 && usageMessages <= messages.length) {
    hidden = Math.max(0, reported - sum(sizes.slice(0, usageMessages)));
    before = reported + sum(sizes.slice(usageMessages));
  }
  if (before <= trigger) {
    return { messages: [...messages], compacted: false, tokens_before: before, tokens_after: before };
  }

  // 3. Tail kept word for word: from the last user message on, at most a quarter of the trigger.
  const n = messages.length;
  let start = 0;
  while (start < n && messages[start].role === "system") start += 1;
  let lastUser = n;
  for (let i = n - 1; i >= start; i--) {
    if (messages[i].role === "user") {
      lastUser = i;
      break;
    }
  }
  let cut = n;
  let tail = 0;
  while (cut > lastUser && tail + sizes[cut - 1] <= Math.floor(trigger / 4)) {
    cut -= 1;
    tail += sizes[cut];
  }
  while (cut < n && messages[cut].role === "tool") cut += 1; // a kept tool result needs its call
  const keepLast = cut <= start ? 0 : n - cut; // keeping everything leaves nothing to summarise

  // 4. Compact and measure again; once more keeping nothing; then stop instead of thrashing.
  let after = before;
  for (const keep of keepLast ? [keepLast, 0] : [0]) {
    let result = await compact(messages, keep);
    // Ending on an assistant message when the model was due to speak makes small models stop.
    const last = n ? messages[n - 1].role : "";
    if ((last === "user" || last === "tool") && result.length && result[result.length - 1].role === "assistant") {
      result = [...result, { role: "user", content: CONTINUE }];
    }
    after = sum(result.map(estimate)) + hidden;
    if (after <= trigger) return { messages: result, compacted: true, tokens_before: before, tokens_after: after };
  }
  throw new Error(
    `auto_compact: still ${after} tokens after compacting, over the limit of ${trigger}; not compacting again`,
  );
}
