# Test driver: reads a scenario input on stdin, calls code_review, prints the review.
# Input: {"diff", "max_chunk_chars", "max_findings", "verify"}. A diff given as a list of lines is joined with "\n".

import copy
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "00-start-here" / "client")]

from code_review import code_review  # noqa: E402
from llm import from_env  # noqa: E402

args = json.load(sys.stdin)
before = copy.deepcopy(args)
try:
    diff = args.get("diff", "")
    if isinstance(diff, list):
        diff = "\n".join(diff)
    out = {"result": code_review(
        diff,
        from_env(),
        max_chunk_chars=args.get("max_chunk_chars", 12000),
        max_findings=args.get("max_findings", 20),
        verify=args.get("verify", False),
    )}
    if args != before:
        out = {"error": "driver: the function changed its input"}
except Exception as e:
    out = {"error": str(e)}
json.dump(out, sys.stdout, ensure_ascii=False)
