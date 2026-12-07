# Test driver: reads a scenario input on stdin, calls probe, prints the result.

import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from probe import probe  # noqa: E402
from llm import from_env  # noqa: E402

json.load(sys.stdin)
try:
    out = {"result": probe(from_env())}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
