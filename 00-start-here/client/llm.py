# llm - the only code in this project that talks to a model (OpenAI-compatible chat endpoint).
#
#   llm = make_llm("http://localhost:8080/v1", "my-model")   # or from_env()
#   reply = llm([{"role": "user", "content": "Say hi"}], tools=None)
#   print(reply["message"]["content"])
#
# reply = {"message": {...}, "usage": {...} or None, "finish_reason": str, "reasoning": str};
# normalise() repairs the ways local servers differ. Standard library only.
# Independent reference code. Not the source of any product.

import json
import os
import urllib.error
import urllib.request

MAX_BYTES = 10_000_000  # the largest reply body read, 10 MB


class LLMError(Exception):
    pass


def make_llm(base_url, model, api_key="", temperature=0, max_tokens=None, timeout=600):
    url = base_url.rstrip("/") + "/chat/completions"
    counter = {"calls": 0}  # numbers invented tool-call ids, across calls

    def llm(messages, tools=None):
        body = {"model": model, "messages": messages, "temperature": temperature, "stream": False}
        if max_tokens is not None:
            body["max_tokens"] = max_tokens
        if tools:
            body["tools"] = tools
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = "Bearer " + api_key
        request = urllib.request.Request(url, json.dumps(body).encode("utf-8"), headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                text = read_capped(response, url)
        except urllib.error.HTTPError as e:
            shown = read_capped(e, url).decode("utf-8", "replace")[:500]
            raise LLMError("HTTP %d: %s" % (e.code, shown)) from None
        except (urllib.error.URLError, OSError) as e:
            reason = e.reason if isinstance(e, urllib.error.URLError) else e
            raise LLMError("cannot reach %s: %s" % (url, reason)) from e
        try:
            data = json.loads(text.decode("utf-8"))
        except ValueError:  # parser details differ by language, so the message stops here
            raise LLMError("the response from %s is not JSON" % url) from None
        return normalise(data, counter)

    return llm


def read_capped(response, url):
    # The body as bytes, refused past MAX_BYTES so a misbehaving server cannot fill memory.
    data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise LLMError("the response from %s is over 10 MB" % url)
    return data


def from_env():
    # LLM_BASE_URL, LLM_MODEL, LLM_API_KEY, LLM_MAX_TOKENS (not a whole number: no limit).
    max_tokens = os.environ.get("LLM_MAX_TOKENS", "").strip()
    return make_llm(
        os.environ.get("LLM_BASE_URL", "http://localhost:8080/v1"),
        os.environ.get("LLM_MODEL", "local"),
        os.environ.get("LLM_API_KEY", ""),
        max_tokens=int(max_tokens) if max_tokens.isascii() and max_tokens.isdigit() else None,
    )


def normalise(data, counter):
    # 1. Take the first choice; content and reasoning must be strings.
    choices = data.get("choices") or []
    if not choices:
        raise LLMError("response has no choices")
    choice = choices[0]
    raw = choice.get("message") or {}
    content = raw.get("content")
    content = content if isinstance(content, str) else ""
    reasoning = raw.get("reasoning_content") or raw.get("reasoning") or ""
    reasoning = reasoning if isinstance(reasoning, str) else ""

    # 2. Thinking text leaked into the answer: move it to reasoning unless the server gave one.
    content, leaked = strip_think(content)
    reasoning = reasoning or leaked

    # 3. The server could not parse a tool call and left it in the text: recover it.
    calls = raw.get("tool_calls") or []
    if not calls:
        content, calls = extract_text_tool_calls(content)

    # 4. Repair each call: arguments as a JSON string, an id the tool result can point at.
    tool_calls = []
    for call in calls:
        function = call.get("function") or {}
        arguments = function.get("arguments")
        if arguments is None:
            arguments = "{}"
        elif not isinstance(arguments, str):  # sent as an object
            arguments = json.dumps(arguments, separators=(",", ":"), ensure_ascii=False)
        call_id = call.get("id")
        if not call_id:
            counter["calls"] += 1
            call_id = "call_%d" % counter["calls"]
        tool_calls.append({"id": call_id, "type": "function",
                           "function": {"name": function.get("name") or "", "arguments": arguments}})

    # 5. Some servers say "stop" after a tool call. "length" is kept: the last call may be cut off.
    message = {"role": "assistant", "content": content}
    finish_reason = choice.get("finish_reason") or "stop"
    if tool_calls:
        message["tool_calls"] = tool_calls
        if finish_reason != "length":
            finish_reason = "tool_calls"

    # 6. Usage only when the server reports an integer prompt_tokens.
    usage = data.get("usage")
    if isinstance(usage, dict) and isinstance(usage.get("prompt_tokens"), int):
        usage = {"prompt_tokens": usage["prompt_tokens"], "completion_tokens": usage.get("completion_tokens") or 0}
    else:
        usage = None
    return {"message": message, "usage": usage, "finish_reason": finish_reason, "reasoning": reasoning}


def strip_think(content):
    # Remove every <think>...</think>; returns (clean content, thinking text). 7 and 8 are the tag lengths.
    thinking = []
    # rule: allow R2 because each turn removes a tag, so the text shrinks
    while (end := content.find("</think>")) >= 0:
        start = content.find("<think>")
        if 0 <= start < end:
            thinking.append(content[start + 7:end])
            content = content[:start] + content[end + 8:]
        else:  # closing tag only: the opening tag was part of the prompt
            thinking.append(content[:end])
            content = content[end + 8:]
    if not thinking:
        return content, ""
    return content.strip(), "\n".join(t.strip() for t in thinking)


def extract_text_tool_calls(content):
    # Recover tool calls the server left as <tool_call>...</tool_call> text; stop at the first that does not parse.
    # A last block with no closing tag runs to the end of the text. 11 and 12 are the tag lengths.
    calls = []
    # rule: allow R2 because each turn removes a tag, so the text shrinks
    while (start := content.find("<tool_call>")) >= 0:
        end = content.find("</tool_call>", start)
        after = end + 12 if end >= 0 else len(content)
        call = parse_tool_call(content[start + 11:end if end >= 0 else after])
        if call is None:
            break
        calls.append(call)
        content = content[:start] + content[after:]
    return (content.strip() if calls else content), calls


def parse_tool_call(text):
    # One block as {"function": {"name", "arguments"}}, or None. Two forms:
    # <function=NAME><parameter=KEY>value</parameter>...</function> (Qwen3), values as strings;
    # {"name": ..., "arguments" or "parameters": ...} (JSON; Llama 3 says "parameters").
    text = text.strip()
    if text.startswith("<function=") and text.endswith("</function>"):
        name, _, rest = text[10:-11].partition(">")
        arguments = {}
        # rule: allow R2 because each turn removes a tag, so the text shrinks
        while (p := rest.find("<parameter=")) >= 0:
            q = rest.find(">", p)
            r = rest.find("</parameter>", q) if q >= 0 else -1
            if r < 0:
                return None
            value = rest[q + 1:r]
            value = value[1:] if value.startswith("\n") else value
            arguments[rest[p + 11:q]] = value[:-1] if value.endswith("\n") else value
            rest = rest[r + 12:]
        return {"function": {"name": name, "arguments": arguments}} if name else None
    try:
        parsed = json.loads(text)
    except ValueError:
        return None
    if not isinstance(parsed, dict) or not isinstance(parsed.get("name"), str):
        return None
    return {"function": {"name": parsed["name"], "arguments": parsed.get("arguments", parsed.get("parameters"))}}
