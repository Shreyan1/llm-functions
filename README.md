# LLM Functions

Plug-and-play functions for building AI coding agents and chatbots, with any model you run yourself.

- Each of the ==small tools inside a coding agent== has ==one directory==: a short page, flowchart, algorithm, pseudocode, and the same code in Python, TypeScript and Rust.
- **Copy one file:** It imports nothing from this site. Pass in ==your model== (any OpenAI-compatible endpoint: llama.cpp, Ollama, LM Studio) and call it.
- **Using an AI assistant?** Point it at the function's `llms.txt`. It holds the exact behaviour, errors and integration notes.
- **New here?** Start with [`00-start-here`](00-start-here/), then [`01-loop/agent-loop`](01-loop/agent-loop/).
- **Not the source code of any product.** It is one tested way each tool can work. How it is tested is [below the listing](#about).

<!-- listing -->

## What this is

- A reference for the small tools inside a coding agent: the loop that lets a model call tools, shrinking a long conversation, undoing file changes, rules for what may run without asking.
- Every function takes your model as an argument. It works with any OpenAI-compatible endpoint, including open-source models on llama.cpp, Ollama or LM Studio.
- Nothing here is copied from, or claims to match, Claude Code, Codex CLI or any other tool.

## How it is tested

- Each function has one list of test cases shared by all three languages.
- **Scripted:** A fake model plays back fixed replies. The Python, TypeScript and Rust results must ==match the expected output exactly==.
- **Real models:** The same code runs several times against small local models (Qwen, Gemma, Llama, DeepSeek). The pass rate is on each page, ==failures included==.
- **Coding rules:** Adapted from NASA/JPL's "Power of Ten" rules for flight software: no recursion, every loop bounded, no function over 60 lines, every error handled, ==zero linter warnings==. A checker runs them on every file.
- **What this does not promise:** No rule set makes code flawless. The rules and tests cover our code; what a model replies is measured, not guaranteed.

```
python3 tools/run_tests.py           # every test case, three languages
python3 tools/check_rules.py --lint  # the coding rules and the linters
```
