# batch - run one instruction on each item of a list, one independent model task per item, in order.
#
#   tools = main_tools + [batch_tool(max_items=10)]                      # what the main model sees
#   out = batch(call["function"]["arguments"], worker, concurrency=1)    # worker(task) -> answer text
#   messages.append({"role": "tool", "tool_call_id": call["id"], "content": out["text"]})
#
# worker raises to fail one item. Returns {"text", "stop_reason", "succeeded", "failed", "results"}.
# Independent reference code. Not the source of any product.

import json
from concurrent.futures import ThreadPoolExecutor

NAME = "batch"
NOTE = "Other helpers handle the other items, so work on this item only. Keep your answer under 150 words."
INSTRUCTION_NAMES = ("instruction", "task", "prompt")  # small models borrow other tools' names
BAD_ARGUMENTS = (
    'batch: the arguments must be a JSON object with an "instruction" string and an "items" list of '
    'strings, such as {"instruction": "Say in one line what this file does.", "items": ["a.py", "b.py"]}'
)
TOO_MANY = "batch: %d items is more than the limit of %d. Call batch again with at most %d items at a time."
EMPTY = "The worker returned an empty answer."
LABEL_CHARS = 100  # how much of each item is repeated in the summary


class BatchError(Exception):
    pass


def batch_tool(max_items=10):
    description = (
        "Run the same instruction on each item of a list, such as each file to review or each failing test "
        "to explain. Each item goes to its own helper, which starts fresh and cannot see this conversation "
        "or the other items, so write the instruction so it can be done from the item alone. You get back "
        "one short answer per item, in the order given, with failures marked. At most %d items per call."
        % max_items
    )
    instruction = {"type": "string", "description": "What to do with each item."}
    items = {"type": "array", "items": {"type": "string"}, "description": "The items, one per entry."}
    parameters = {"type": "object", "properties": {"instruction": instruction, "items": items},
                  "required": ["instruction", "items"]}
    return {"type": "function", "function": {"name": NAME, "description": description, "parameters": parameters}}


def batch(arguments, worker, concurrency=1, max_items=10, max_result_chars=1000):
    if concurrency < 1:
        raise BatchError("batch: concurrency must be 1 or more")
    if max_items < 1:
        raise BatchError("batch: max_items must be 1 or more")
    if max_result_chars < 1:
        raise BatchError("batch: max_result_chars must be 1 or more")
    # 1. Read the instruction and the items. A bad call is the main model's to fix, so it gets text back.
    instruction, items, repeats = read_arguments(arguments)
    if not instruction or not items:
        return stopped(BAD_ARGUMENTS, "bad_arguments")
    # 2. Cap the total before any work starts.
    if len(items) > max_items:
        return stopped(TOO_MANY % (len(items), max_items, max_items), "too_many")

    # 3. One self-contained task per item.
    tasks = [instruction + "\n\nItem: " + item + "\n\n" + NOTE for item in items]

    # 4. Run at most `concurrency` at once. map() keeps item order, whatever order they finish in.
    with ThreadPoolExecutor(max_workers=min(concurrency, len(items))) as pool:
        results = list(pool.map(lambda i: run_one(worker, items[i], tasks[i], max_result_chars), range(len(items))))

    # 5. Summarise: counts first, then one block per item.
    succeeded = sum(1 for r in results if r["ok"])
    failed = len(results) - succeeded
    text = "Items run: %d. Succeeded: %d. Failed: %d." % (len(results), succeeded, failed)
    if repeats:
        text += " Repeated items run once: %d." % repeats
    for n, r in enumerate(results, 1):
        text += "\n\n[%d] %s\n%s%s" % (n, label(r["item"]), "" if r["ok"] else "Failed: ", r["text"])
    return {"text": text, "stop_reason": "done", "succeeded": succeeded, "failed": failed, "results": results}


def read_arguments(arguments):
    # (instruction, items, repeats dropped). Blank items are dropped, and each repeat runs once.
    try:
        args = json.loads(arguments)
    except ValueError:
        return "", [], 0
    if not isinstance(args, dict):
        return "", [], 0
    instruction = next((args[k].strip() for k in INSTRUCTION_NAMES
                        if isinstance(args.get(k), str) and args[k].strip()), "")
    value = args.get("items")
    if isinstance(value, str):  # small models send the list as one string: JSON text, or one item per line
        value = parse_list(value)
    if not isinstance(value, list):
        return instruction, [], 0
    items, seen, repeats = [], set(), 0
    for v in value:
        text = (v if isinstance(v, str) else json.dumps(v, separators=(",", ":"), ensure_ascii=False)).strip()
        if text in seen:
            repeats += 1
        elif text:
            seen.add(text)
            items.append(text)
    return instruction, items, repeats


def parse_list(text):
    try:
        parsed = json.loads(text)
    except ValueError:
        parsed = None
    return parsed if isinstance(parsed, list) else text.split("\n")


def run_one(worker, item, task, cap):
    # One item's result. A failure is recorded here and never stops the other items.
    try:
        answer = worker(task).strip()
    except Exception as e:
        return {"item": item, "ok": False, "text": clip(str(e) or type(e).__name__, cap)}
    if not answer:
        return {"item": item, "ok": False, "text": EMPTY}
    return {"item": item, "ok": True, "text": clip(answer, cap)}


def clip(text, cap):
    # Every answer lands in the main conversation, so each one is bounded.
    if len(text) <= cap:
        return text
    return text[:cap] + "\n[... %d more characters not shown]" % (len(text) - cap)


def label(item):
    # The item's first line, shortened: an item can be a whole test log.
    short = item.split("\n", 1)[0][:LABEL_CHARS]
    return short if short == item else short + "..."


def stopped(text, stop_reason):
    return {"text": text, "stop_reason": stop_reason, "succeeded": 0, "failed": 0, "results": []}
