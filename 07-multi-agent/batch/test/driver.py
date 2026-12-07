# Test driver: reads a scenario input on stdin, runs batch with a model worker or a fake one, prints the result.
#
# Three kinds of input:
#   {"tool": true, "max_items"?}                     the tool definition for the main model
#   {"arguments", "concurrency"?, ...}               each item is one model request (system + task)
#   {"arguments", "fake": [[key, answer]], "barrier"?, ...}   no model: the first key found in the task
#       picks the answer ("raise: why" fails the item); with "barrier": n, n items must be in flight
#       at once before any answers, and the result gains "peak_in_flight".

import copy
import json
import pathlib
import sys
import threading

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from batch import batch, batch_tool  # noqa: E402
from llm import from_env  # noqa: E402

WORKER_SYSTEM = "You do one small task. Reply with the answer only, in plain text."

args = json.load(sys.stdin)
before = copy.deepcopy(args)
llm = from_env()
lock = threading.Lock()
flight = {"now": 0, "peak": 0}
barrier = threading.Barrier(args["barrier"], timeout=10) if args.get("barrier") else None


def model_worker(task):
    reply = llm([{"role": "system", "content": WORKER_SYSTEM}, {"role": "user", "content": task}], None)
    return reply["message"]["content"]


def fake_worker(task):
    with lock:
        flight["now"] += 1
        flight["peak"] = max(flight["peak"], flight["now"])
    try:
        if barrier is not None:
            barrier.wait()
        answer = next((a for key, a in args["fake"] if key in task), "no fake answer")
        if answer.startswith("raise: "):
            raise RuntimeError(answer[len("raise: "):])
        return answer
    finally:
        with lock:
            flight["now"] -= 1


try:
    if "tool" in args:
        result = batch_tool(args.get("max_items", 10))
    else:
        result = batch(
            args["arguments"],
            fake_worker if "fake" in args else model_worker,
            concurrency=args.get("concurrency", 1),
            max_items=args.get("max_items", 10),
            max_result_chars=args.get("max_result_chars", 1000),
        )
        if barrier is not None:
            result = dict(result, peak_in_flight=flight["peak"])
    out = {"result": result} if args == before else {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
