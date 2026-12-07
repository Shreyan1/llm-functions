// effort - turn one effort level (off, fast, low, medium, high) into the request fields for your server.
//
//   const settings = effort("low", "llama.cpp", 2048);
//   const body = { model: "my-model", messages, ...settings.fields };   // then send it
//   checkReply(reply);                    // throws if the thinking left no answer
//
// server: openai, llama.cpp, vllm, ollama or lmstudio. Returns {fields, thinking, thinking_budget, clamped}.
// Independent reference code. Not the source of any product.

type Message = { role: string; content: string; tool_calls?: unknown[] };
type Reply = { message: Message; finish_reason?: string; reasoning?: string };
type Fields = Record<string, unknown>;
export type Settings = { fields: Fields; thinking: boolean; thinking_budget: number; clamped: boolean };

const LEVELS = ["off", "fast", "low", "medium", "high"] as const;
const SERVERS = ["openai", "llama.cpp", "vllm", "ollama", "lmstudio"] as const;
const MODES = ["none", "optional", "always"] as const;
const BUDGETS = { low: 1024, medium: 4096, high: 16384 } as const;
const NO_ANSWER =
  "check_reply: the reply reached the output limit before any answer was written. The model probably " +
  'spent it all on thinking: use a lower level, "off" or "fast", or raise max_output';
const CUT_SHORT = "check_reply: the answer was cut off at the output limit after the thinking. Raise max_output";
const STOPPED = 'check_reply: the model stopped after its thinking without writing an answer. Try again with "off"';

export function effort(
  level: string,
  server: string,
  maxOutput: number,
  { answerTokens = 1024, thinkingMode = "optional" }: { answerTokens?: number; thinkingMode?: string } = {},
): Settings {
  // 1. Check every argument, so a typo never becomes a silent default.
  if (!(LEVELS as readonly string[]).includes(level)) {
    throw new Error(`effort: unknown level "${level}"; use off, fast, low, medium or high`);
  }
  if (!(SERVERS as readonly string[]).includes(server)) {
    throw new Error(`effort: unknown server "${server}"; use openai, llama.cpp, vllm, ollama or lmstudio`);
  }
  if (!(MODES as readonly string[]).includes(thinkingMode)) {
    throw new Error(`effort: unknown thinking_mode "${thinkingMode}"; use none, optional or always`);
  }
  if (!Number.isInteger(maxOutput) || maxOutput < 1) {
    throw new Error("effort: max_output must be a whole number, 1 or more");
  }
  if (!Number.isInteger(answerTokens) || answerTokens < 1) {
    throw new Error("effort: answer_tokens must be a whole number, 1 or more");
  }
  if (answerTokens > maxOutput) {
    throw new Error(
      `effort: answer_tokens (${answerTokens}) is more than max_output (${maxOutput}), so the answer cannot fit`,
    );
  }

  // 2. Decide whether the model thinks, and at which level.
  if (level === "off" && thinkingMode === "always") {
    throw new Error('effort: this model always thinks, so "off" cannot be honoured; use "fast"');
  }
  const thinking = thinkingMode === "always" || (thinkingMode === "optional" && level !== "off" && level !== "fast");
  // fast on a model that must think: the lowest level
  const named = level === "off" || level === "fast" ? "low" : (level as keyof typeof BUDGETS);

  // 3. Size the thinking budget from the room left after the answer.
  let budget = 0;
  let clamped = false;
  if (thinking) {
    const room = maxOutput - answerTokens;
    if (room < 1) {
      throw new Error(
        `effort: no room to think, because max_output (${maxOutput}) leaves nothing after answer_tokens ` +
          `(${answerTokens}). Raise max_output, or use "off" or "fast"`,
      );
    }
    budget = Math.min(BUDGETS[named], room);
    clamped = room < BUDGETS[named];
  }

  // 4. Write the fields this server reads. A model with no thinking mode gets only the output limit.
  const fields: Fields = thinkingMode === "none" ? {} : serverFields(server, thinking, named, budget);
  fields[server === "openai" ? "max_completion_tokens" : "max_tokens"] = maxOutput;
  return { fields, thinking, thinking_budget: budget, clamped };
}

function serverFields(server: string, thinking: boolean, named: string, budget: number): Fields {
  // The thinking switches each server documents; see README for which are tested.
  if (server === "openai" || server === "ollama" || server === "lmstudio") {
    return { reasoning_effort: thinking ? named : "none" };
  }
  const fields: Fields = { chat_template_kwargs: { enable_thinking: thinking } };
  if (thinking) fields.reasoning_effort = named;
  if (server === "llama.cpp") {
    fields.reasoning_budget_tokens = budget; // 0 when off: the template switch and the budget together, as tested here
  } else if (thinking) {
    fields.thinking_token_budget = budget;
  }
  return fields;
}

export function checkReply(reply: Reply): void {
  // 5. Catch the reply a thinking model leaves when it runs out of room. Throws; returns nothing.
  const message = reply.message;
  const text = (message.content ?? "").trim();
  const unclosed = text.startsWith("<think>") && !text.includes("</think>"); // cut off mid-thought, tags in the text
  const answered = (text !== "" && !unclosed) || (message.tool_calls ?? []).length > 0;
  const reasoning = unclosed || (reply.reasoning ?? "").trim() !== "";
  if (reply.finish_reason === "length") {
    if (!answered) throw new Error(NO_ANSWER); // thinking used the whole output; servers that hide it look the same
    if (reasoning) throw new Error(CUT_SHORT);
  }
  if (!answered && reasoning) throw new Error(STOPPED);
}
