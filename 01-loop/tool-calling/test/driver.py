# Test driver: builds fake tools from the input table, runs the tool calls, prints the results.
# With "request" in the input it first asks the model (live cases); otherwise the
# assistant message comes from the input.

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from tool_calling import run_tool_calls  # noqa: E402
from llm import from_env  # noqa: E402


# read_file: a table of files. add: a + b. echo: returns text.
# show_args: the arguments as JSON. fail: always errors with the given text.
def make_handlers(table):
    handlers = {}
    for name, setting in table.items():
        if name == "read_file":
            def read_file(args, files=setting):
                if args["path"] not in files:
                    raise ValueError("no such file: " + args["path"])
                return files[args["path"]]
            handlers[name] = read_file
        elif name == "add":
            handlers[name] = lambda args: str(args["a"] + args["b"])
        elif name == "echo":
            handlers[name] = lambda args: args["text"]
        elif name == "show_args":
            handlers[name] = lambda args: json.dumps(args, separators=(",", ":"), ensure_ascii=False)
        elif name == "fail":
            def fail(args, text=setting):
                raise RuntimeError(text)
            handlers[name] = fail
    return handlers


args = json.load(sys.stdin)
try:
    out = {"result": {}}
    message = args.get("message")
    if "request" in args:
        message = from_env()([{"role": "user", "content": args["request"]}], args["tools"])["message"]
        out["result"]["reply"] = message
    before = copy.deepcopy((args, message))
    out["result"]["messages"] = run_tool_calls(message, args["tools"], make_handlers(args["handlers"]),
                                               max_result_chars=args.get("max_result_chars", 8000))
    if (args, message) != before:
        out = {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
