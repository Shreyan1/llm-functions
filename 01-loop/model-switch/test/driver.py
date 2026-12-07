# Test driver: builds fake models over the scripted server, runs the steps through model_switch, prints the result.

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from llm import from_env, make_llm  # noqa: E402
from model_switch import model_command, model_switch  # noqa: E402

args = json.load(sys.stdin)
before = copy.deepcopy(args)
server = from_env()


def fake_model(spec):
    # Raises each scripted error in turn (null: answer), then answers from the scripted server.
    # "url" uses the real client at that address instead. "keep" puts the reasoning back into the
    # message, as a client for an API that wants it back would: "field" or "think".
    if "url" in spec:
        return make_llm(spec["url"], spec["name"])
    script = list(spec.get("script", []))

    def llm(messages, tools=None):
        step = script.pop(0) if script else None
        if step is not None:
            raise RuntimeError(step)
        reply = server(messages, tools)
        message, reasoning = dict(reply["message"]), reply["reasoning"]
        if reasoning and spec.get("keep") == "field":
            message["reasoning_content"] = reasoning
        if reasoning and spec.get("keep") == "think":
            message["content"] = "<think>" + reasoning + "</think>" + message["content"]
        return dict(reply, message=message)

    return llm


try:
    models = [(spec["name"], fake_model(spec)) for spec in args["models"]]
    session = copy.deepcopy(args["session"])
    llm = model_switch(models, session)
    convo, turns = list(args.get("messages", [])), []
    for step in args.get("steps", []):
        if "command" in step:
            turns.append({"command": model_command(step["command"], models, session)})
            continue
        if "set_active" in step:
            session["active"] = step["set_active"]
            continue
        if "keep_last" in step:  # what compaction does to the list: system message + the last few
            convo = convo[:1] + convo[len(convo) - step["keep_last"]:]
            continue
        if "user" in step:
            convo.append({"role": "user", "content": step["user"]})
        if "tool" in step:
            convo += [{"role": "tool", "tool_call_id": c["id"], "content": step["tool"]}
                      for c in convo[-1].get("tool_calls", [])]
        reply = llm(convo, args.get("tools") or None)
        convo.append(reply["message"])
        turns.append({"model": reply["model"], "content": reply["message"]["content"]})
    out = {"result": {"turns": turns, "messages": convo, "session": session}}
    if args != before:
        out = {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
