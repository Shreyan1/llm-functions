// side_question - answer a quick question about a conversation without changing it.
//
//   import { sideQuestion } from "./side_question.ts";
//   const answer = await sideQuestion(messages, llm, "Which file did we change first?");
//   const answer2 = await sideQuestion(messages, llm, "What was the port?", agentTools);
//
// messages: OpenAI-style chat messages, in any state. llm(messages, tools) => Promise<{ message }>.
// Returns the answer string. Nothing is appended anywhere; `tools` is only passed through.
// Independent reference code. Not the source of any product.

type ToolCall = { id: string; type: "function"; function: { name: string; arguments: string } };
type Message = { role: string; content: string; tool_calls?: ToolCall[]; tool_call_id?: string };
type Tool = { type: "function"; function: { name: string; description?: string; parameters?: unknown } };
type Reply = { message: Message };
type LLM = (messages: Message[], tools?: Tool[] | null) => Promise<Reply>;

const REQUEST = `This is a side question about the conversation above. It is not part of the task.
Answer it briefly, using only what is in the conversation above.
Do not continue the task and do not call any tools.
If the conversation does not contain the answer, say so.

Question: `;
const PLACEHOLDER = "(still running)"; // result text for a tool call that has not finished
const BRIDGE = "(working on it)"; // stands in for the reply an unanswered user message is waiting for

export async function sideQuestion(
  messages: Message[],
  llm: LLM,
  question: string,
  tools: Tool[] | null = null,
): Promise<string> {
  // 1. An empty question is an error.
  if (!question.trim()) throw new Error("side_question: the question is empty");

  // 2. Copy the conversation.
  const request = [...messages];

  // 3. If the last assistant message is followed only by tool results, add a placeholder
  //    result for each call without one. Chat templates reject a call with no result.
  const last = messages.map((m) => m.role).lastIndexOf("assistant");
  const tail = messages.slice(last + 1);
  if (last >= 0 && tail.every((m) => m.role === "tool")) {
    const done = new Set(tail.map((m) => m.tool_call_id));
    for (const call of messages[last].tool_calls ?? []) {
      if (!done.has(call.id)) request.push({ role: "tool", tool_call_id: call.id, content: PLACEHOLDER });
    }
  }

  // 4. Never two user messages in a row: bridge after an unanswered user message.
  if (request.length > 0 && request[request.length - 1].role === "user") {
    request.push({ role: "assistant", content: BRIDGE });
  }

  // 5. Add the question inside the instruction.
  request.push({ role: "user", content: REQUEST + question });

  // 6. Ask once. `tools` goes through unchanged; the instruction forbids using them.
  const message = (await llm(request, tools)).message;

  // 7. A tool call is never run. Text next to a call is still the answer; a call alone is an error.
  const answer = message.content.trim();
  if (answer) return answer;
  const calls = message.tool_calls ?? [];
  if (calls.length > 0) {
    throw new Error("side_question: the model called the tool " + calls[0].function.name + " instead of answering");
  }
  throw new Error("side_question: the model returned an empty answer");
}
