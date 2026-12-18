# LLM Functions

Tested building blocks for AI coding agents and chatbots that run on your own model. Copy one function into your project, or put many together into a full tool, in Python, TypeScript or Rust.

**Who it is for**

- **Adding one feature:** Your chatbot or agent needs one piece, such as shrinking a long conversation, an edit tool or undo. Copy that ==one file==. It imports nothing from this site. Pass in your model and call it.
- **Building a full tool:** An internal chatbot with all the utilities, or an opencode-style app where people download a model and run it. The functions cover the loop, context, memory, sessions, tools, safety and several agents working together, and each one's notes say how it fits with the others.
- **New here?** Start with [`00-start-here`](00-start-here/), then [`01-loop/agent-loop`](01-loop/agent-loop/).
- **Not the source code of any product.** It is one tested way each tool can work. How it is tested is [below the listing](#about).

<!-- column -->

**What you get**

- **Every function explained:** A page with a flowchart, the algorithm and pseudocode, and the same code in Python, TypeScript and Rust.
- **Made for small local models:** They cut replies off, write broken tool calls and overflow the context window. Each function deals with these, on any OpenAI-compatible server such as llama.cpp, Ollama or LM Studio.
- **Check it on your model first:** Each page shows which local models passed, ==failures included==, with every request and reply. [One command](#test-it-with-your-own-model) runs the same tests on yours.
- **Works with your AI assistant:** Point it at a function's `llms.txt`, or see [the guide for AI assistants](#for-ai-assistants-and-coding-agents).

<!-- listing -->

## What this is

- A reference for the building blocks inside AI coding agents and chatbots, such as the loop that lets a model call tools, shrinking a long conversation, undoing file changes and rules for what may run without asking.
- Use one function, or many together. Every function takes your model as an argument and works with any OpenAI-compatible endpoint, including open-source models on llama.cpp, Ollama or LM Studio.
- A free reference, not a supported product. [What is not tested](#what-is-not-tested) is listed below, so you know what to check yourself.
- Nothing here is copied from, or claims to match, Claude Code, Codex CLI or any other tool.

## How it is tested

- Each function has one list of test cases shared by all three languages.
- **Scripted:** A fake model plays back fixed replies. The Python, TypeScript and Rust results must ==match the expected output exactly==.
- **Real models:** The same code runs several times against small local models (Qwen, Gemma, Llama, DeepSeek). The pass rate is on each page, ==failures included==, with a log of every request and reply so anyone can check a result.
- **Coding rules:** Adapted from NASA/JPL's "Power of Ten" rules for flight software, namely no recursion, every loop bounded, no function over 60 lines, every error handled, ==zero linter warnings==. A checker runs them on every file.
- **Versions:** Python 3.11 or later, Node 22 or later, Rust 1.88 or later. Every change is tested on Linux; the oldest and newest versions were checked on macOS.

```sh
# every test case, in all three languages
python3 tools/run_tests.py
# the coding rules and the linters
python3 tools/check_rules.py --lint
```

## What is not tested

No rule set makes code flawless, and what a model replies is measured, not guaranteed. These were never run, so check them yourself if they matter to you.

- **Windows.** No test has run on Windows. `shell`, `sandbox`, `hooks`, `mcp` and `suggest-rules` use Unix shells or process groups and need changes there.
- **Other model servers.** Only llama.cpp was used. Ollama, LM Studio, vLLM and hosted APIs speak the same chat format, but each has its own quirks.
- **Other models and settings.** Only the small models named on each page, a few runs each at temperature 0. Nothing larger than 9B was tried, and higher temperatures, where replies vary more, were not.
- **Many functions together.** Each function is tested on its own. ==A full chatbot or coding tool built from several of them has not been tested as a whole==, so test your combination, and read each function's `llms.txt` for how it fits with the others.
- **Hostile timing.** The checkpoints page names one race, avoided by running nothing else during a rewind.

## Test it with your own model

Before you build on these, run the real-model cases against the model and server you will use. Clone [the repository](https://github.com/Shreyan1/llm-functions), start your server, run the lines for it, then the tests. Python 3.11 alone is enough, since the model sees the same requests from all three languages.

```sh
# llama.cpp
export LLM_BASE_URL=http://localhost:8080/v1
export LLM_MODEL=local

# Ollama
export LLM_BASE_URL=http://localhost:11434/v1
export LLM_MODEL=qwen3:4b

# LM Studio
export LLM_BASE_URL=http://localhost:1234/v1
export LLM_MODEL=your-model

python3 tools/run_tests.py --live \
    --runs 3 --lang py
```

It ends with a summary of which functions passed every run on your model. Add `--log-dir runs` to keep every request and reply, so you can see why a case failed. Add a function's folder, such as `05-tools/edit-file`, to test only that one. Nothing in the repository is changed.

## For AI assistants and coding agents

This site is written to be read by AI assistants as well as people. [`llms.txt`](llms.txt) is the map. It lists every function on one line, with a link to its full specification. [`llms-full.txt`](llms-full.txt) holds every specification in one file, without the code.

- **One function in detail:** Each function directory has an `llms.txt` with its exact behaviour, errors, edge cases and integration notes, and an `index.md` with its page as plain Markdown.
- **The code itself:** Each source file is also served as plain text with `.txt` added, for example [`02-context/compact/compact.py.txt`](02-context/compact/compact.py.txt). Fetch that one, because the site's host serves `.py` as binary, `.rs` as XML and `.ts` as video.
- **Test results:** Each function's `VERIFIED` file, also at `VERIFIED.txt`, lists its scripted results and every real-model run, each with a hash of the code it ran on. The tests fail if the scripted results are for older code, and a page marks any real-model run made on an earlier version.

To use a function in your own project, paste this into your coding assistant:

```text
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
