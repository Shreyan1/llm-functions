// clear_tool_results: free context by replacing old tool output with a short note. No model call.
//     const out = clearToolResults(messages);
//     const out2 = clearToolResults(messages, { keepRecent: 5, minBatchChars: 20000 });
//     messages = out.messages;    // also out.cleared and out.chars_freed
// Takes OpenAI-style messages; returns a new array in the same order, only old tool content changes.
// Independent reference code. Not the source of any product.

type ToolCall = { id: string; type: "function"; function: { name: string; arguments: string } };
type Message = { role: string; content: string; tool_calls?: ToolCall[]; tool_call_id?: string };
type Options = {
  keepRecent?: number;
  minChars?: number;
  minBatchChars?: number;
  excludeTools?: string[];
  maxArgsChars?: number;
};
type Result = { messages: Message[]; cleared: number; chars_freed: number };

const START = "[Old output of ";
const END = "Call the tool again if you need it.]";

export function clearToolResults(messages: Message[], options: Options = {}): Result {
  const { keepRecent = 3, minChars = 200, minBatchChars = 2000, excludeTools = [], maxArgsChars = 80 } = options;
  // 1. Protect the last keepRecent tool messages, and every result in a batch the model has not
  //    answered yet (tool messages at the very end): it is still using them.
  let batch = 0;
  while (batch < messages.length && messages[messages.length - 1 - batch].role === "tool") batch++;
  const protectedFrom = messages.filter((m) => m.role === "tool").length - Math.max(keepRecent, batch);
  const calls = new Map<string, [string, string]>(); // tool_call id -> [name, arguments]
  const result: Message[] = [];
  let freed = 0, cleared = 0, seen = 0;
  for (const m of messages) {
    // 2. Remember each call, then look at each tool result once.
    for (const call of m.tool_calls ?? []) calls.set(call.id, [call.function.name, call.function.arguments]);
    result.push(m);
    if (m.role !== "tool") continue;
    seen++;
    const content = m.content ?? "";
    const length = Array.from(content).length;
    if (seen > protectedFrom || length < minChars) continue;
    if (content.startsWith(START) && content.endsWith(END)) continue; // already cleared
    const [name, args] = calls.get(m.tool_call_id ?? "") ?? ["unknown", ""];
    if (excludeTools.includes(name)) continue;
    // 3. Build the note. Long arguments are left out so it never becomes a new big message.
    const where = name + (args !== "" && Array.from(args).length <= maxArgsChars ? " (arguments " + args + ")" : "");
    const size = String(length).replace(/\B(?=(\d{3})+(?!\d))/g, ","); // 4210 -> 4,210
    const note = START + where + " cleared to save space: " + size + " characters. " + END;
    const noteLength = Array.from(note).length;
    if (noteLength >= length) continue; // clearing would not save anything
    result[result.length - 1] = { ...m, content: note };
    freed += length - noteLength;
    cleared++;
  }
  // 4. Batch rule: an edited old message makes the server reprocess everything after it
  //    (prompt cache miss), so do nothing until the saving is worth that.
  if (freed < minBatchChars || cleared === 0) return { messages: [...messages], cleared: 0, chars_freed: 0 };
  return { messages: result, cleared, chars_freed: freed };
}
