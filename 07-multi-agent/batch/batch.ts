// batch - run one instruction on each item of a list, one independent model task per item, in order.
//
//   const tools = [...mainTools, batchTool(10)];                           // what the main model sees
//   const out = await batch(call.function.arguments, worker, { concurrency: 1 });   // worker(task) => answer
//   messages.push({ role: "tool", tool_call_id: call.id, content: out.text });
//
// worker throws to fail one item. Returns {text, stop_reason, succeeded, failed, results}.
// Independent reference code. Not the source of any product.

type Tool = { type: "function"; function: { name: string; description?: string; parameters?: unknown } };
type Worker = (task: string) => Promise<string> | string;
export type ItemResult = { item: string; ok: boolean; text: string };
export type BatchResult = {
  text: string; stop_reason: string; succeeded: number; failed: number; results: ItemResult[];
};

const NAME = "batch";
const NOTE = "Other helpers handle the other items, so work on this item only. Keep your answer under 150 words.";
const INSTRUCTION_NAMES = ["instruction", "task", "prompt"] as const; // small models borrow other tools' names
const BAD_ARGUMENTS =
  'batch: the arguments must be a JSON object with an "instruction" string and an "items" list of ' +
  'strings, such as {"instruction": "Say in one line what this file does.", "items": ["a.py", "b.py"]}';
const EMPTY = "The worker returned an empty answer.";
const LABEL_CHARS = 100; // how much of each item is repeated in the summary

export function batchTool(maxItems: number = 10): Tool {
  const description =
    "Run the same instruction on each item of a list, such as each file to review or each failing test " +
    "to explain. Each item goes to its own helper, which starts fresh and cannot see this conversation " +
    "or the other items, so write the instruction so it can be done from the item alone. You get back " +
    "one short answer per item, in the order given, with failures marked. At most " + maxItems + " items per call.";
  const instruction = { type: "string", description: "What to do with each item." };
  const items = { type: "array", items: { type: "string" }, description: "The items, one per entry." };
  const parameters = { type: "object", properties: { instruction, items }, required: ["instruction", "items"] };
  return { type: "function", function: { name: NAME, description, parameters } };
}

export async function batch(
  argumentsText: string,
  worker: Worker,
  { concurrency = 1, maxItems = 10, maxResultChars = 1000 } = {},
): Promise<BatchResult> {
  if (concurrency < 1) throw new Error("batch: concurrency must be 1 or more");
  if (maxItems < 1) throw new Error("batch: max_items must be 1 or more");
  if (maxResultChars < 1) throw new Error("batch: max_result_chars must be 1 or more");
  // 1. Read the instruction and the items. A bad call is the main model's to fix, so it gets text back.
  const { instruction, items, repeats } = readArguments(argumentsText);
  if (!instruction || !items.length) return stopped(BAD_ARGUMENTS, "bad_arguments");
  // 2. Cap the total before any work starts.
  if (items.length > maxItems) {
    const text = "batch: " + items.length + " items is more than the limit of " + maxItems +
      ". Call batch again with at most " + maxItems + " items at a time.";
    return stopped(text, "too_many");
  }

  // 3. One self-contained task per item.
  const tasks = items.map((item) => instruction + "\n\nItem: " + item + "\n\n" + NOTE);

  // 4. Run at most `concurrency` at once. Each lane takes the next item; results land by index.
  const results: ItemResult[] = new Array(items.length);
  let next = 0;
  const lane = async (): Promise<void> => {
    while (next < items.length) {
      const i = next++;
      results[i] = await runOne(worker, items[i], tasks[i], maxResultChars);
    }
  };
  await Promise.all(Array.from({ length: Math.min(concurrency, items.length) }, lane));

  // 5. Summarise: counts first, then one block per item.
  const succeeded = results.filter((r) => r.ok).length;
  const failed = results.length - succeeded;
  let text = "Items run: " + results.length + ". Succeeded: " + succeeded + ". Failed: " + failed + ".";
  if (repeats) text += " Repeated items run once: " + repeats + ".";
  results.forEach((r, n) => {
    text += "\n\n[" + (n + 1) + "] " + label(r.item) + "\n" + (r.ok ? "" : "Failed: ") + r.text;
  });
  return { text, stop_reason: "done", succeeded, failed, results };
}

function readArguments(argumentsText: string): { instruction: string; items: string[]; repeats: number } {
  // Blank items are dropped, and each repeat runs once.
  let args: unknown;
  try {
    args = JSON.parse(argumentsText);
  } catch {
    return { instruction: "", items: [], repeats: 0 };
  }
  if (typeof args !== "object" || args === null || Array.isArray(args)) {
    return { instruction: "", items: [], repeats: 0 };
  }
  const a = args as Record<string, unknown>;
  const name = INSTRUCTION_NAMES.find((k) => typeof a[k] === "string" && (a[k] as string).trim());
  const instruction = name ? (a[name] as string).trim() : "";
  let value = a.items;
  if (typeof value === "string") value = parseList(value); // small models send the list as one string
  if (!Array.isArray(value)) return { instruction, items: [], repeats: 0 };
  const items: string[] = [];
  const seen = new Set<string>();
  let repeats = 0;
  for (const v of value) {
    const text = (typeof v === "string" ? v : JSON.stringify(v)).trim();
    if (seen.has(text)) {
      repeats++;
    } else if (text) {
      seen.add(text);
      items.push(text);
    }
  }
  return { instruction, items, repeats };
}

function parseList(text: string): unknown[] {
  // JSON text, or one item per line.
  let parsed: unknown = null;
  try {
    parsed = JSON.parse(text);
  } catch {
    parsed = null;
  }
  return Array.isArray(parsed) ? parsed : text.split("\n");
}

async function runOne(worker: Worker, item: string, task: string, cap: number): Promise<ItemResult> {
  // One item's result. A failure is recorded here and never stops the other items.
  let answer: string;
  try {
    answer = (await worker(task)).trim();
  } catch (e) {
    const why = e instanceof Error ? e.message || e.name : String(e);
    return { item, ok: false, text: clip(why, cap) };
  }
  if (!answer) return { item, ok: false, text: EMPTY };
  return { item, ok: true, text: clip(answer, cap) };
}

function clip(text: string, cap: number): string {
  // Every answer lands in the main conversation, so each one is bounded.
  const chars = Array.from(text); // code points, not UTF-16 units
  if (chars.length <= cap) return text;
  return chars.slice(0, cap).join("") + "\n[... " + (chars.length - cap) + " more characters not shown]";
}

function label(item: string): string {
  // The item's first line, shortened: an item can be a whole test log.
  const short = Array.from(item.split("\n")[0]).slice(0, LABEL_CHARS).join("");
  return short === item ? short : short + "...";
}

function stopped(text: string, stopReason: string): BatchResult {
  return { text, stop_reason: stopReason, succeeded: 0, failed: 0, results: [] };
}
