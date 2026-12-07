# batch

`batch` runs one instruction on every item of a list, each as its own fresh model task, a few at a time, and returns one result per item in order.

Known as: `/batch` (Claude Code), parallel subagents (Claude Code, Codex, Gemini CLI), fan-out, map over items.

## What it does

Some jobs are one small task repeated, such as reviewing each changed file or explaining each failing test. The main model calls `batch` for these. It sends each item to a worker function you pass in, usually a `subagent`, so every item gets ==a fresh conversation of its own== and none of them sees the others. It runs at most `concurrency` items at once, refuses a list longer than `max_items`, and returns the answers in the order of the list, with failures marked.

`batch_tool(max_items)` returns the tool definition the main model sees, and `batch(arguments, worker, concurrency, max_items, max_result_chars)` runs one call of it. For example:

```
main model   batch {"instruction": "Explain why this test fails.", "items": ["test_login", "test_logout"]}
workers      test_login -> answer        test_logout -> HTTP 500 (a failure, recorded)
tool result  Items run: 2. Succeeded: 1. Failed: 1.  [1] test_login ...  [2] test_logout Failed: ...
```

## The problem

Done in one conversation, or with a careless loop, a list of tasks goes wrong in three ways:

- **The window fills up:** Ten file reviews in the main conversation leave ten files of text there, sent again with every later request.
- **One failure stops the rest:** A loop that raises on the third item loses the answers to the first two and never runs the last seven.
- **Too much at once:** A model can ask for 200 items, or a caller can start them all together, which a local server answers with queueing, timeouts or `503` errors.

## Flowchart

The whole function at a glance. The loop is what each lane does, and several lanes run it at once.

```flowchart
start: BATCH(arguments, worker, concurrency, max_items)
step: Read the instruction and the items
if: Instruction or items missing? | yes: end: Return how to call the tool
if: More items than max_items? | yes: end: Return the limit, run nothing
step: Build one self-contained task per item
step: Start min(concurrency, items) lanes
loop:
if: Items left to take? | no: exit
step: A free lane takes the next item and runs the worker
if: Worker failed or answer empty? | yes: step: Record the failure as this item's result | again
step: Record the clipped answer in the item's own slot
again:
end: Return the counts and one result per item, in order
```

## Algorithm

The same path in words. Steps 1 and 2 check the call before any work, steps 3 and 4 do the work, and step 5 reports it.

1. **Read:** Take the instruction and the items from the call, dropping blanks and repeats. With no instruction or no items, the model is told how to call the tool, because the mistake is its to fix. {lines 1-6}
2. **Cap:** A list longer than `max_items` is refused before anything runs, with the limit in the message, so the model can split the list and call again. {lines 7-8}
3. **Build tasks:** Each task is the instruction, the item and a short note saying other helpers have the other items and the answer should stay under 150 words. {line 9}
4. **Run:** Start `concurrency` lanes, never more than there are items. Each lane takes the next item, runs the worker and stores the result in that item's slot. A worker that fails or answers with nothing gives a failed result, and the lane carries on. {lines 10-15, 19-22}
5. **Summarise:** Count the successes and failures, then write one block per item, numbered in list order, with each answer clipped to `max_result_chars`. {lines 16-18}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
BATCH(arguments, worker, concurrency, max_items, max_result_chars)
 1  if concurrency < 1 or max_items < 1 or max_result_chars < 1 then error
 2  instruction ← trimmed "instruction" string in arguments   ▷ or "task", "prompt"
 3  list ← arguments.items          ▷ a single string is read as JSON, else as lines
 4  items ← trimmed non-blank entries of list, each kept once, in order
 5  if instruction is blank or items is empty then
 6      return BAD_ARGUMENTS, "bad_arguments"                 ▷ no work done
 7  if length(items) > max_items then
 8      return TOO_MANY, "too_many"                           ▷ nothing has run
 9  for each i do task[i] ← instruction + "Item: " + items[i] + NOTE
10  next ← 1; n ← length(items)
11  start min(concurrency, n) lanes, each doing
12      while next ≤ n do
13          i ← next; next ← next + 1               ▷ atomic, so no item runs twice
14          results[i] ← RUN-ONE(items[i], task[i])   ▷ slot i, not finish order
15  wait for every lane to finish
16  succeeded ← number of ok results; failed ← n − succeeded
17  text ← counts + for each i: "[i]", LABEL(items[i]), "Failed: " if not ok, text
18  return text, "done", succeeded, failed, results
RUN-ONE(item, task)
19  call worker(task)
20  if it failed with error e then return (item, not ok, CLIP(message of e))
21  answer ← trimmed reply; if answer is empty then return (item, not ok, EMPTY)
22  return (item, ok, CLIP(answer))                ▷ at most max_result_chars
```

`LABEL` repeats only the first line of an item, up to 100 characters, because an item can be a whole test log. `CLIP` adds a note saying how many characters were cut.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Why a worker function instead of a model call?** The worker decides how one item is done, usually a `subagent` with read-only tools, sometimes one plain request. `batch` stays the same either way.
- **Threads, a promise pool or std::thread?** Python uses a `ThreadPoolExecutor`, because model calls are network waits and threads wait well. TypeScript has one event loop, so `concurrency` async lanes pull the next index. Rust uses `std::thread::scope` with an atomic counter, so threads borrow the items without copying and no async runtime is needed. In all three, ==results go into the item's own slot==, so order never depends on which item finishes first.
- **Refuse a long list, or run the first part?** Refuse, before any work. The model learns the limit and splits the list.
- **What happens when an item fails?** It becomes that item's result and the others carry on. There are no retries, because how to retry depends on the worker.
- **How are tests kept exact?** Cases that call the scripted model run at concurrency 1, because it answers in arrival order. Concurrency cases use a fake worker that waits until that many items are in flight, which proves the items overlap and the cap holds.
- **What is left out?** Cancelling the rest when many items fail, time limits per item, separate worktrees for edits, and progress reports while running.

## Use it

Give the main model `batch_tool()`, and run its calls with a worker that starts a fresh subagent per item.

```python
import json
from llm import make_llm                  # 00-start-here/client/llm.py
from subagent import subagent             # 07-multi-agent/subagent
from batch import batch, batch_tool

llm = make_llm("http://localhost:8080/v1", "my-model")
def worker(task):                         # one fresh subagent per item
    out = subagent(json.dumps({"task": task}), llm, read_only_tools, run_tools, max_turns=6)
    if out["stop_reason"] != "done":
        raise RuntimeError(out["text"])   # recorded as this item's failure
    return out["text"]
out = batch(call["function"]["arguments"], worker, concurrency=1)    # out["text"] is the tool result
```

## Code

The same function in three languages. Each file is complete on its own, so copy one, pass in your worker, and call it.

{{code}}

## On local models

Small models on your own machine fail in ways large hosted ones rarely do. These are the failures this function was written around.

- **One request at a time:** Ollama is documented as serving one request at a time on most backends unless `OLLAMA_NUM_PARALLEL` is set ([FAQ](https://docs.ollama.com/faq)), and llama-server's slot count is set with `--parallel` ([server README](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md)). Concurrency 1 runs the items one after another, each still in its own fresh task. Above the slot count, extra requests only queue. ==Use 1 for a local server==, or its slot count; for a hosted API, a small number such as 4 that stays under its rate limit.
- **Parallel slots cost memory:** Ollama documents that 4 parallel requests at a 2K context need memory for 8K. More slots can mean less window per item.
- **The list as one string:** Small models send `"items": "[\"a.py\"]"` or one item per line. Both are read as a list (pseudocode line 3), blanks are dropped and repeats run once.
- **The instruction under another name:** `task` and `prompt` are accepted too (pseudocode line 2).
- **Empty and long answers:** An empty answer is a failure (pseudocode line 21), and each answer is clipped so ten of them cannot fill the main window.

## How it was tested

{{verified}}

## In real tools

Three agents that fan work out, and what their public docs say. Nothing here is copied from them.

- **Claude Code:** `/batch` is documented as splitting a large change into 5 to 30 independent units, then running one background subagent per unit in its own worktree. Separately, at least 20 subagents can run at once by default, and spawning past the limit fails with an error. [Commands](https://code.claude.com/docs/en/commands), [Subagents](https://code.claude.com/docs/en/sub-agents)
- **Codex:** Documented as capping open agent threads with `agents.max_concurrent_threads_per_session` and waiting for all requested results before one combined response, as `batch` does. It recommends parallel agents for read-heavy work. [Subagents](https://learn.chatgpt.com/docs/agent-configuration/subagents)
- **Gemini CLI:** Documented as running many instances of the same subagent at once, with a warning that parallel edits can collide and usage limits are reached sooner. [Announcement](https://developers.googleblog.com/subagents-have-arrived-in-gemini-cli/)
