# probe

`probe` sends five small requests to a model and server and reports which agent basics work, such as tool calls and long context.

Known as: model health check, tool-calling smoke test.

## What it does

Before you build an agent on a new model or server setting, `probe` checks that the basics work. It runs ==seven checks with five requests== and returns `{"checks": [...], "ok": bool, "summary": str}`, where each check has a name, a pass or fail, and a sentence saying what happened.

The checks always come back in the same order, and the rest of this page numbers them that way:

1. `replies`
2. `reports_usage`
3. `calls_a_tool`
4. `arguments_are_valid`
5. `uses_tool_result`
6. `answers_without_tools_when_not_needed`
7. `keeps_long_context`

`probe` ==never raises==. A request that fails becomes a failed check with the error as its detail, and the remaining checks still run, so one problem does not hide the others. `ok` is true when the five required checks pass. `reports_usage` and `answers_without_tools_when_not_needed` are warnings. They can fail without changing `ok`, and the summary names them.

## The problem

When an agent "does nothing" on a local model, the cause is usually one of a few, namely no tool-call support, a template that rejects tool results, compulsive tool calls, or a context window so small that the start of the conversation is dropped without an error.

==They all look alike from outside==. The agent stalls or gives a wrong answer, and nothing says why. `probe` tests each cause on its own with a request that only that cause can fail.

## Flowchart

The whole function at a glance. Checks 4 and 5 run only when check 3 found a tool call; every other check runs regardless.

```flowchart
start: PROBE(llm)
step: 1 replies: ask a plain question
step: 2 reports_usage (warning): look for token counts in that reply
step: 3 calls_a_tool: offer one tool and ask for it
if: Tool called? | yes: step: 4 and 5: arguments parse, and the tool result is used
step: 6 no tool when not needed (warning): ask an unrelated question
step: 7 keeps_long_context: ask for a fact from the start of a long prompt
end: Report: usable if the five required checks passed
```

## Algorithm

The same path in words. Each step is one request, except the report at the end, which makes none.

1. **Ask:** A plain question, with no tools, must get a non-empty answer. The token counts for `reports_usage` come from this same reply. {lines 1-3}
2. **Call:** Offer one tool, `get_stock_count`, and ask the model to use it. The model must call that tool and not answer in text. {lines 4-6}
3. **Arguments:** The call's arguments must parse as a JSON object whose `item` is "widget". If there was no call, checks 4 and 5 are marked skipped, because there is nothing to inspect. {lines 7-11}
4. **Result:** Send back a made-up result, "Units in stock: 7243". The final answer must contain that number and make no further call, which shows the server accepts tool messages and the model reads them. {lines 12-14}
5. **Restraint:** Ask an unrelated question with the tool still offered. The model must answer in text without calling it. {lines 15-16}
6. **Long context:** Put a fact at the start of a prompt of about 6,000 estimated tokens and ask for it at the end. If it is lost and the server counted far fewer tokens than were sent, say the prompt was truncated. {lines 17-20}
7. **Report:** Usable if the five required checks passed. Warnings are only named in the summary. {lines 21-22}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
PROBE(llm)
 1  r1 ← ASK(llm, [user: PLAIN], no tools)         ▷ an error fails the check
 2  record replies: pass if r1 has text  ▷ empty + length: say output limit hit
 3  record reports_usage: pass if r1 has token counts ▷ warning; no request
 4  r3 ← ASK(llm, [user: TOOL_REQUEST], [get_stock_count])
 5  record calls_a_tool: pass if r3 has a call to get_stock_count
 6  call ← that call, or none
 7  if call = none then
 8      record arguments_are_valid and uses_tool_result as "skipped"
 9  else
10      record arguments_are_valid: pass if arguments parse to an object
11          whose item, trimmed and lower-cased, is "widget"
12      msgs ← [user: TOOL_REQUEST, assistant: call, tool: "Units in stock: 7243"]
13      r5 ← ASK(llm, msgs, [get_stock_count])
14      record uses_tool_result: pass if r5 has no call and its digits contain 7243
15  r6 ← ASK(llm, [user: NO_TOOL_QUESTION], [get_stock_count])
16  record answers_without_tools_when_not_needed: pass if r6 has text, no call
17  prompt ← FACT + FILLER(24000 bytes) + LONG_QUESTION
18  r7 ← ASK(llm, [user: prompt], no tools)
19  record keeps_long_context: pass if r7's digits contain 4821
20      if not, and r7.usage.prompt_tokens × 2 < estimate then say "truncated"
21  failed ← failing checks that are not warnings
22  return {checks, ok: failed is empty, summary: usable / not usable + warnings}
```

- `digits(x)` keeps only 0-9, so "7,243" matches 7243.
- The estimate on line 20 is the prompt's size in bytes divided by four, rounded up.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Why does `reports_usage` make no request?** It reads the first reply. A separate request would tell you nothing more.
- **Why the fact at the start?** Servers that overflow drop the oldest text first, so the start of the prompt is where a too-small window shows.
- **Why digits only?** A real model answered "7,243" to 7243. Comparing digits alone accepts that, and spaces or a dot as well.
- **Why two warnings?** An agent can estimate tokens and survives an extra tool call. The tool runs, its result goes back, and the model carries on. No tool call at all, or an ignored result, stops an agent, so those checks stay required.
- **Why one call back in check 5?** Some templates reject a call without a result, so only the call being answered is sent back.
- **Why varied filler?** One sentence repeated is easy for a model to skip. The filler is varied but made by a small fixed generator, so it is the same in all three languages.
- **What do the checks match in the field?** Checks 3 and 4 match the leaderboard's `simple` category, check 6 matches `irrelevance` and check 7 matches long context.

## Use it

Run it once whenever you change the model or the server settings. From a shell, `python3 probe.py` reads `LLM_BASE_URL`, `LLM_MODEL` and `LLM_API_KEY`, prints one line per check and the summary, and exits with 1 if the setup is not usable. From code:

```python
from llm import from_env      # 00-start-here/client/llm.py
from probe import probe

result = probe(from_env())
print(result["summary"])
for check in result["checks"]:
    print("PASS" if check["ok"] else "FAIL", check["name"], check["detail"])
```

## Code

The same function in three languages. Each file is complete on its own, so pass in your model and call it.

{{code}}

## On local models

These are the failures small models and local servers show, and what `probe` reports for each.

- **The tool call comes back as text:** Some servers leave an unparsed call in the content, and some have no parser enabled. The client rescues the `<tool_call>` text form; when it cannot, `calls_a_tool` fails.
- **The template rejects tool messages:** The server's error becomes the detail of `uses_tool_result`, with a note that the chat template may reject tool results.
- **Compulsive tool calls:** A small model called `get_stock_count` with item "Italy". ==The no-tool check (check 6) catches it.==
- **Thinking uses the whole output:** A thinking model can spend all its output on thinking and return nothing. In checks 1 and 6, an empty reply cut off at the output limit says so, instead of the generic empty-reply message.
- **Silent truncation:** A small context drops the start of the prompt with no error. The long-context check (check 7) needs room for about 6,500 tokens, and when it fails it names the setting to raise; see `connect` for server setup.

## How it was tested

{{verified}}

## In real tools

Benchmarks and servers that deal with the same failures, and what each documents. Nothing here is copied from them.

- **Berkeley function-calling leaderboard:** Categories include `simple`, `irrelevance` (functions offered that do not fit) and `multi_turn_long_context`. [Test categories](https://github.com/ShishirPatil/gorilla/blob/main/berkeley-function-call-leaderboard/TEST_CATEGORIES.md)
- **Ollama:** Default context is 4k tokens under 24 GiB of VRAM; 64,000 is recommended for agents. [Context length](https://docs.ollama.com/context-length)
- **LM Studio:** An unparsed tool call is left in `message.content`. [Tool use](https://lmstudio.ai/docs/developer/openai-compat/tools)
- **vLLM:** Tool calling needs `--enable-auto-tool-choice` and a `--tool-call-parser`. [Tool calling](https://docs.vllm.ai/en/latest/features/tool_calling/)
- **llama.cpp:** Lists DeepSeek R1 as seeming reluctant to call tools; extreme KV-cache quantization can degrade tool calling. [function-calling.md](https://github.com/ggml-org/llama.cpp/blob/master/docs/function-calling.md)
