# LLM Functions

Tested functions for building AI coding agents and chatbots, tested in Python, TypeScript and Rust and on real local models, for any model you run yourself.

**What you get**

- Each of the ==small tools inside a coding agent== has ==one directory==, with a page that explains it, a flowchart, the algorithm, pseudocode, and the same code in Python, TypeScript and Rust.
- **Copy one file:** It imports nothing from this site. Pass in ==your model== and call it.
- **New here?** Start with [`00-start-here`](00-start-here/), then [`01-loop/agent-loop`](01-loop/agent-loop/).
- **Not the source code of any product.** It is one tested way each tool can work. How it is tested is [below the listing](#about).

<!-- column -->

**How it helps you**

- **The hard cases are handled:** Small local models cut replies off, write broken tool calls and overflow the context window. Each function deals with these, and its page says how.
- **Your model, your server:** Anything with an OpenAI-compatible endpoint works, such as llama.cpp, Ollama, LM Studio or a hosted API.
- **Know before you build:** Each function shows which local models passed its real-model tests, ==failures included==.
- **Works with your AI assistant:** Point it at a function's `llms.txt`, or see [the guide for AI assistants](#for-ai-assistants-and-coding-agents).

<!-- listing -->

## What this is

- A reference for the small tools inside a coding agent, such as the loop that lets a model call tools, shrinking a long conversation, undoing file changes and rules for what may run without asking.
- Every function takes your model as an argument. It works with any OpenAI-compatible endpoint, including open-source models on llama.cpp, Ollama or LM Studio.
- Nothing here is copied from, or claims to match, Claude Code, Codex CLI or any other tool.

## How it is tested

- Each function has one list of test cases shared by all three languages.
- **Scripted:** A fake model plays back fixed replies. The Python, TypeScript and Rust results must ==match the expected output exactly==.
- **Real models:** The same code runs several times against small local models (Qwen, Gemma, Llama, DeepSeek). The pass rate is on each page, ==failures included==, with a log of every request and reply so anyone can check a result.
- **Coding rules:** Adapted from NASA/JPL's "Power of Ten" rules for flight software, namely no recursion, every loop bounded, no function over 60 lines, every error handled, ==zero linter warnings==. A checker runs them on every file.
- **What this does not promise:** No rule set makes code flawless. The rules and tests cover our code; what a model replies is measured, not guaranteed.

```
python3 tools/run_tests.py           # every test case, three languages
python3 tools/check_rules.py --lint  # the coding rules and the linters
```

## For AI assistants and coding agents

This site is written to be read by AI assistants as well as people. [`llms.txt`](llms.txt) is the map. It lists every function on one line, with a link to its full specification. [`llms-full.txt`](llms-full.txt) holds every specification in one file, without the code.

- **One function in detail:** Each function directory has an `llms.txt` with its exact behaviour, errors, edge cases and integration notes, and an `index.md` with its page as plain Markdown.
- **The code itself:** Each source file is served as plain text at its own path, for example [`02-context/compact/compact.py`](02-context/compact/compact.py).
- **Test results:** Each function's `VERIFIED` file lists its scripted results and every real-model run, each with a hash of the code it ran on. The tests fail if the scripted results are for older code, and a page marks any real-model run made on an earlier version.

To use a function in your own project, paste this into your coding assistant:

```
Read https://llm-functions.shreyanbasuray.com/llms.txt and pick the function I need.
Then read that function's llms.txt and copy its code in my language into my project.
Keep its behaviour and error messages exactly, and pass in my model as the llm argument.
Show me the code before adding it, and tell me if it runs commands, edits files or fetches pages.
```

## Security fixes

Copied code does not update itself. If you copied one of these functions before the date shown, copy it again.

- **2026-12-18, `edit-file`:** Saves wrote to a fixed temporary name, `<file>.edit-tmp`. A repository that shipped that name as a symbolic link could have the write land on a file outside the project. Saves now create a temporary file with a random name, only if nothing has that name yet. Found by an outside code review.
- **2026-12-18, `checkpoints`:** The index and the copies were written to fixed names in the store, with the same risk when the store sits inside the project. Every file is now created only if nothing has that name, and `rewind` checks each path again just before changing it.
- **2026-12-18, `web-fetch`:** The address check let through some ranges that are not public, such as the documentation range 192.0.2.0/24 and the benchmarking range 198.18.0.0/15. It now refuses every range IANA marks as not globally reachable. Found by an outside code review.

To report a problem privately, see [SECURITY.md](SECURITY.md).

## Licence

- **Code:** [MIT No Attribution](LICENSE). Copy any function into any project, commercial or not, with no credit and no notice. This includes the code and pseudocode on every page. It comes as is, with no warranty.
- **Text:** The explanations on the pages and in the `llms.txt` files are [CC BY 4.0](LICENSE-DOCS). Reuse them with a credit and a link.
- **Models and names:** The run logs hold replies from Qwen3.5, Gemma 4, Llama 3.2 and DeepSeek-R1-Distill models, each under its own licence. Llama 3.2 is licensed under the Llama 3.2 Community License, Copyright © Meta Platforms, Inc. All Rights Reserved. Product and model names are trademarks of their owners, and this site is not affiliated with any of them. See [NOTICE](NOTICE).
