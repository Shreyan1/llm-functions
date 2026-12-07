# Test driver: reads a scenario input on stdin, runs loop with a fake clock, prints the result.
#
# Each run is one model call. If "statuses" is given, run n sees statuses[n] (the last one repeats)
# as a system message, standing in for the build or deploy being watched.

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from llm import from_env  # noqa: E402
from loop import loop  # noqa: E402

args = json.load(sys.stdin)
before = copy.deepcopy(args)
clock, slept, calls = [args.get("start", 1000)], [], [0]


def now():
    return clock[0]


def sleep(seconds):
    slept.append(seconds)
    clock[0] += seconds


def run(text):
    calls[0] += 1
    clock[0] += args.get("run_seconds", 30)  # each run takes this long on the fake clock
    if args.get("broken_run"):
        return 42
    messages = [{"role": "user", "content": text}]
    statuses = args.get("statuses", [])
    if statuses:
        status = statuses[min(calls[0], len(statuses)) - 1]
        messages = [{"role": "system", "content": "The latest build status is: " + status}] + messages
    return llm(messages, None)["message"]["content"]


try:
    llm = from_env()
    result = loop(args["prompt"], run, now, sleep,
                  interval=args.get("interval", 300), min_interval=args.get("min_interval", 60),
                  max_interval=args.get("max_interval", 3600), max_runs=args.get("max_runs", 100),
                  max_seconds=args.get("max_seconds", 86400), max_failures=args.get("max_failures", 3),
                  done_marker=args.get("done_marker", "LOOP_DONE"), self_paced=args.get("self_paced", False),
                  note_chars=args.get("note_chars", 600))
    out = {"result": dict(result, slept=slept)}
    if args != before:
        out = {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
