# 00-start-here

The model client, a fake model server for tests, a model health check, local server setup, and the one contract every function follows.

## The contract

Every function works on the same two things.

- **A list of messages**, plain objects in the OpenAI chat format:

```json
{"role": "system", "content": "You are a coding assistant."}
{"role": "user", "content": "Read a.txt"}
{"role": "assistant", "content": "", "tool_calls": [{"id": "call_1", "type": "function",
    "function": {"name": "read_file", "arguments": "{\"path\":\"a.txt\"}"}}]}
{"role": "tool", "tool_call_id": "call_1", "content": "hello"}
```

- **A model you pass in**, a function `llm(messages, tools)` that returns:

```
{"message": {...assistant message...}, "usage": {...} or null,
 "finish_reason": "stop", "reasoning": ""}
```

- ==No function imports a client, a framework, or another function== from this project. Use the client in `client`, or wrap your own library in ten lines.

## In this directory

- `client`: The only code that talks to a model. Speaks the OpenAI-compatible chat endpoint and repairs the ways local servers differ.
- `fake-server`: A model that says exactly what you tell it to. Used by every test.
- `probe`: Checks in under a minute whether your model and server are fit for agent work. ==Run it first.==

## Try it without a model

```sh
python3 tools/run_tests.py 02-context/compact
```
