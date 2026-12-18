# connect

`connect` shows how to point these functions at a model you run yourself on llama.cpp, Ollama or LM Studio, through its OpenAI-compatible endpoint.

Known as: local LLM setup, OpenAI-compatible server configuration.

## What you need

Every function here talks to a model through one small client, and that client speaks a single, widely copied format, the OpenAI chat API. So the job is to run a program on your machine that loads a model and answers in that format. Once it does, the functions cannot tell it apart from a hosted service.

- Any server with an ==OpenAI-compatible chat endpoint== (`/v1/chat/completions`) and a model that can call tools.
- Three settings, namely the base URL, the model name, and ==a context window big enough for agent work==. The context window is how much text one request may hold, and an agent fills it quickly because every file it reads and every command it runs stays in the conversation.
- **Check it first:** Run `probe`. It tells you in under a minute whether the model and server are fit for agent work.

The client reads its settings from environment variables, so each section below ends the same way. Set `LLM_BASE_URL` and `LLM_MODEL`, then run `probe`.

## llama.cpp

llama.cpp runs a model file directly, with no app and no account. Its `llama-server` program loads one model file (a `.gguf` file you download) and serves it on the port you choose.

```sh
llama-server -m your-model.gguf -c 16384 --port 8080
export LLM_BASE_URL=http://127.0.0.1:8080/v1 LLM_MODEL=your-model
python3 00-start-here/probe/probe.py
```

The first line starts the server, the second tells the client where to find it, and the third checks the result. Leave the server running in its own terminal while you work.

- **Context:** `-c` sets it. The default is small; 16,000 tokens is a workable minimum.
- **Thinking models:** A small reasoning model can spend its whole output on thinking. Add `--reasoning off --reasoning-budget 0` to switch thinking off. Use both, because `--reasoning off` switches it off in the chat template, and on its own the budget can cut a model off mid-reply. With a system message and tools, gemma-4 opened its thought block, was stopped at once and returned an empty answer.
- **Check that tools reach the model:** If a model's chat template has no place for tools, llama.cpp drops them without a warning, and the model answers as if it had none. DeepSeek-R1-Distill-Qwen-1.5B does this. To check, send a request with a tool to `/apply-template` and look for the tool in the prompt it prints:

  ```
  curl -s http://127.0.0.1:8080/apply-template -H 'Content-Type: application/json' -d '{"messages":[{"role":"user","content":"hi"}],"tools":[{"type":"function","function":{"name":"add","parameters":{"type":"object"}}}]}'
  ```
- **Tested here:** Every result on this site was produced with llama.cpp and these settings.

## Ollama

Ollama manages models for you. It downloads them by name and runs a server in the background. That makes it the easiest start, but its default context window is the setting most likely to cause trouble.

```sh
ollama pull your-model
OLLAMA_CONTEXT_LENGTH=32000 ollama serve
export LLM_BASE_URL=http://localhost:11434/v1 LLM_MODEL=your-model
python3 00-start-here/probe/probe.py
```

The first line downloads the model, the second starts the server with a larger context, and the last two point the client at it and check it.

- **Context is the usual trap:** Ollama's documented default is ==4,000 tokens on machines with under 24 GiB of video memory==. That is too small for an agent. Raise it with `OLLAMA_CONTEXT_LENGTH` or the slider in the app, and confirm with `ollama ps`. [Context length](https://docs.ollama.com/context-length)
- **API key:** Not needed; leave `LLM_API_KEY` empty. [OpenAI compatibility](https://docs.ollama.com/api/openai-compatibility)
- **`tool_choice`:** Documented as not supported. Nothing here sends it.
- **Not run by us yet:** These settings come from Ollama's documentation. The results on this site are from llama.cpp.

## LM Studio

LM Studio is a desktop app with a window for finding, downloading and loading models. Its server is started from inside the app, so there is no server command to type; you only point the client at it.

```sh
export LLM_BASE_URL=http://localhost:1234/v1 LLM_MODEL=your-model
python3 00-start-here/probe/probe.py
```

- Start the local server in the app and load a model first. Port 1234 is the app's default.
- **Context:** Set the context length when you load the model.
- **Not run by us yet:** Results here are from llama.cpp.

## Other servers

The three servers above are where most people start, but the functions depend only on the endpoint, not on any one server.

- Anything that speaks the same endpoint works the same way, such as vLLM, a hosted API or a proxy.
- If the server needs a key, set `LLM_API_KEY`. To cap the reply length, set `LLM_MAX_TOKENS`.
- Or skip the client, because every function takes `llm(messages, tools)`, so wrap whatever library you already use in ten lines.
