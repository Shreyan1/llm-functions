#!/usr/bin/env python3
# check_rules.py - check the function files against our adaptation of the "Power of Ten" rules.
#
#     python3 tools/check_rules.py                       every function directory
#     python3 tools/check_rules.py 05-tools/edit-file    some directories or files only
#     python3 tools/check_rules.py --lint                also run ruff, tsc and cargo clippy (R10)
#
# R1 no recursion. R2 every loop has a visible bound. R4 no function over 60 lines of code.
# R6 module level holds constants only. R7 no swallowed errors; no unwrap/expect/let _ in Rust.
# R8 no metaprogramming or type escapes. R9 no unsafe access. R10 no warning suppressions, and
# with --lint no linter findings. M1 no line over 120 characters. M2 no Python string used as a
# comment. M3 file over 200 lines (a note: printed, never fails).
#
# Python is read with ast. TypeScript and Rust are read by blanking out comments and strings,
# then scanning lines and matching braces: simple and explainable, so it errs towards false
# positives. Silence one with a comment on the same line or the line before:
#     // rule: allow R2 because each turn removes one tag, so the text shrinks
# Every honoured allow is listed. An allow without a reason is itself a finding.

import ast
import bisect
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAX_FUNC, MAX_LINE, MAX_FILE = 60, 120, 200
ALLOW = re.compile(r"rule:\s*allow\s+([RM]\d+(?:\s*,\s*[RM]\d+)*)(?:\s+because\s+(\S.*))?")
PY_META = ("eval", "exec", "compile", "__import__", "getattr", "setattr", "delattr", "globals", "locals", "vars")
PY_META_IMPORTS = ("importlib", "ctypes", "pickle", "marshal")
PY_CONST_CALLS = ("frozenset", "tuple", "re.compile", "Path", "object")
PY_ENDLESS = ("count", "cycle", "repeat")
SEARCHES = ("find", "index", "indexOf", "search", "match", "exec")  # while find(...) >= 0: the bound is hidden
BOUND = re.compile(r"(?<![=\-:])[<>]")  # a comparison <, <=, >, >= (not => -> ::<)
# Comments, strings and (TypeScript) regex literals, in the order a tokenizer meets them.
NOISE = {  # rule: allow R6 because these lookup tables are only read
    "ts": re.compile(r"(?P<c>//[^\n]*|/\*[\s\S]*?\*/)"
                     r"|(?P<s>\"(\\.|[^\"\\\n])*\"|'(\\.|[^'\\\n])*'|`(\\[\s\S]|[^`\\])*`)"
                     r"|(?<=[(,=:\[!&|?{};])(?P<r>\s*/(\\.|\[(\\.|[^\]\\\n])*\]|[^/\\\n\[*])(\\.|\[(\\.|[^\]\\\n])*\]"
                     r"|[^/\\\n\[])*/)"),
    "rs": re.compile(r"(?P<c>//[^\n]*|/\*[\s\S]*?\*/)|(?P<s>(?<!\w)r(?P<h>#*)\"[\s\S]*?\"(?P=h)"
                     r"|\"(\\[\s\S]|[^\"\\])*\"|'(\\.|[^\\'])')"),
}
FN = {  # rule: allow R6 because these lookup tables are only read
    "ts": re.compile(r"^\s*(?:export\s+)?(?:async\s+)?function\s*\*?\s*(\w+)|^\s*(?:export\s+)?(?:const|let)\s+"
                     r"(\w+)\s*(?::[^=]*)?=\s*(?:async\s*)?(?:function\b|\(.*=>(?=\s*\{))"),
    "rs": re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:(?:const|async|unsafe)\s+)*fn\s+(\w+)()"),
}
CALL = re.compile(r"(?<![\w.])(\w+)\s*\(")
RS_ERRORS = ((r"\.unwrap\(\)", "unwrap() panics"), (r"\.expect\(", "expect() panics"),
             (r"\blet\s+_\s*=", "let _ = discards a Result"), (r"\.ok\(\)\s*;", ".ok(); discards an error"),
             (r"\b(panic|unreachable|todo|unimplemented)!", "a panic instead of Err"))


def find_cycles(graph):
    # graph: name -> names it calls. Returns name -> the call path that leads back to it.
    found = {}
    for start in graph:
        parent, todo = {start: None}, [start]
        for name in todo:  # breadth-first; each name joins todo at most once
            if start in graph[name]:
                path = [name]
                for _ in parent:  # walk the parent links back to start
                    if path[-1] == start:
                        break
                    path.append(parent[path[-1]])
                found[start] = path[::-1] + [start]
                break
            for callee in sorted(graph[name] - parent.keys()):
                parent[callee] = name
                todo.append(callee)
    return found


def recursion_and_size(funcs, lines, out):
    # funcs: (name, first line, last line, names it calls). Lines of code exclude blanks and comments.
    names = {f[0] for f in funcs}
    graph = {}
    for name, first, last, calls in funcs:
        graph.setdefault(name, set()).update(calls & names)
        size = sum(1 for s in lines[first - 1:last] if s.strip() and not s.strip().startswith("#"))
        if size > MAX_FUNC:
            out.append((first, "R4", "function %s is %d lines of code (limit %d)" % (name, size, MAX_FUNC)))
    cycles = find_cycles(graph)
    out += [(first, "R1", "function %s is recursive: %s" % (name, " -> ".join(cycles[name])))
            for name, first, _, _ in funcs if name in cycles]


def check_py(text, driver):
    out, tree, lines = [], ast.parse(text), text.splitlines()
    defs = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    recursion_and_size([(f.name, f.lineno, f.end_lineno, {c.func.id for c in ast.walk(f) if isinstance(c, ast.Call)
                         and isinstance(c.func, ast.Name)}) for f in defs], lines, out)
    for n in ast.walk(tree):
        if isinstance(n, ast.While):
            # A bound is a < or > comparison that does not compare the result of a search.
            searches = [c for c in ast.walk(n.test) if isinstance(c, ast.Call) and ast.unparse(c.func)
                        .split(".")[-1] in SEARCHES]
            bounded = any(isinstance(op, (ast.Lt, ast.LtE, ast.Gt, ast.GtE)) for c in ast.walk(n.test)
                          if isinstance(c, ast.Compare) and not set(ast.walk(c)) & set(searches) for op in c.ops)
            if isinstance(n.test, ast.Constant) and n.test.value:
                out.append((n.lineno, "R2", "while True has no bound: put a counter or limit in the condition"))
            elif not bounded:
                out.append((n.lineno, "R2", "search loop: the bound (the text shrinks each turn) is not visible"
                            if searches else "while condition has no visible bound (no < or > comparison)"))
        elif isinstance(n, ast.For) and isinstance(n.iter, ast.Call):
            name = ast.unparse(n.iter.func).split(".")[-1]
            if name in PY_ENDLESS or (name == "iter" and len(n.iter.args) == 2):
                out.append((n.lineno, "R2", "for loop over an endless iterator (%s)" % name))
        elif isinstance(n, ast.Global):
            out.append((n.lineno, "R6", "global %s: module-level state changed from a function" % ", ".join(n.names)))
        elif isinstance(n, ast.ExceptHandler):
            used = any(isinstance(c, ast.Raise) or (isinstance(c, ast.Name) and c.id == n.name) for c in ast.walk(n))
            if n.type is None:
                out.append((n.lineno, "R7", "bare except: catches everything, including mistakes"))
            elif all(isinstance(s, ast.Pass) or (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))
                     for s in n.body):
                out.append((n.lineno, "R7", "except that does nothing: the error is swallowed"))
            elif ast.unparse(n.type) in ("Exception", "BaseException") and not used:
                out.append((n.lineno, "R7", "broad except neither uses nor re-raises the error"))
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in PY_META:
            out.append((n.lineno, "R8", "%s() is metaprogramming: use plain code or a dict" % n.func.id))
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            mods = [a.name for a in n.names] if isinstance(n, ast.Import) else [n.module or ""]
            out += [(n.lineno, "R8", "import %s: dynamic code or raw memory" % m)
                    for m in mods if m.split(".")[0] in PY_META_IMPORTS]
        elif isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str):
            out.append((n.lineno, "M2", "string used as a comment: use # comments"))
    if not driver:  # a driver is a script: its module level is its main program
        for stmt, in_class in module_level(tree):
            out += [(stmt.lineno, "R6", m) for m in module_state_py(stmt, in_class)]
    out += [(i, "R10", "warning suppressed: fix the code instead") for i, s in enumerate(lines, 1)
            if re.search(r"#\s*(noqa(?!: E402$)|type:\s*ignore|pylint:\s*disable)", s.rstrip())]
    return out


def module_level(tree):
    # Module-level statements, one level into if/try blocks and class bodies (not the __main__ guard).
    for stmt in tree.body:
        yield stmt, False
        if isinstance(stmt, ast.If) and "__main__" not in ast.unparse(stmt.test):
            yield from ((s, False) for s in stmt.body + stmt.orelse)
        elif isinstance(stmt, ast.Try):
            yield from ((s, False) for s in stmt.body + [s for h in stmt.handlers for s in h.body])
        elif isinstance(stmt, ast.ClassDef):
            yield from ((s, True) for s in stmt.body)


def module_state_py(stmt, in_class):
    if not isinstance(stmt, (ast.Assign, ast.AnnAssign, ast.AugAssign)) or stmt.value is None:
        return []
    targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
    names = ", ".join(t.id for t in targets if isinstance(t, ast.Name))
    if isinstance(stmt, ast.AugAssign):
        return ["module-level %s is changed in place" % names]
    if isinstance(stmt.value, (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp)):
        return ["module-level %s is a mutable container: use a tuple or frozenset" % names]
    if isinstance(stmt.value, ast.Call) and ast.unparse(stmt.value.func) not in PY_CONST_CALLS:
        return ["module-level %s = %s(...) may hold state" % (names, ast.unparse(stmt.value.func))]
    if names and not names.replace(", ", "").replace("_", "").isupper() and not in_class:
        return ["module-level %s is a variable name: constants are UPPER_CASE" % names]
    return []


def strip(text, lang):
    # Blank out comments and strings, keeping every line break: strings become "" and regexes /_/.
    def blank(m):
        kind = "c" if m.group("c") else "s" if m.group("s") else "r"
        return {"c": "", "s": '""', "r": "/_/"}[kind] + "\n" * m.group(0).count("\n")
    return NOISE[lang].sub(blank, text)


def match_close(code, start):
    # Index of the bracket that closes the one at code[start].
    pair, depth = {"{": "}", "[": "]", "(": ")"}[code[start]], 0
    for j in range(start, len(code)):
        depth += (code[j] == code[start]) - (code[j] == pair)
        if depth == 0:
            return j
    return len(code) - 1


def check_c_like(text, lang, driver):
    out, code = [], strip(text, lang)
    starts = [0] + [m.end() for m in re.finditer("\n", code)]  # offset of each line
    lines, funcs = code.split("\n"), []
    for no, s in enumerate(lines, 1):
        m = FN[lang].match(s)
        depth, j = 0, starts[no - 1] + (m.end() if m else 0)
        while m and j < len(code) and depth >= 0 and not (code[j] in "{;" and depth == 0):  # to the body's {
            depth += (code[j] == "(") - (code[j] == ")")
            j += 1
        if m and j < len(code) and code[j] == "{":
            end = match_close(code, j)
            calls = set(CALL.findall(code[j + 1:end]))
            funcs.append((m.group(1) or m.group(2), no, bisect.bisect_right(starts, end), calls))
    recursion_and_size(funcs, lines, out)
    depth = 0
    for no, s in enumerate(lines, 1):
        out += [(no, rule, msg) for rule, msg in scan_line(s, lang, depth, code, starts[no - 1])
                if not (driver and rule == "R6")]
        depth += s.count("{") - s.count("}")
    swallow = r"\bcatch\s*(\([^)]*\))?\s*\{\s*\}" if lang == "ts" else r"\bErr\(_\)\s*=>\s*(\{\s*\}|\(\))"
    out += [(bisect.bisect_right(starts, m.start()), "R7", "empty catch: the error is swallowed")
            for m in re.finditer(swallow, code)]
    for no, s in enumerate(text.split("\n"), 1):
        if lang == "ts" and re.search(r"@ts-(ignore|expect-error|nocheck)", s):
            out.append((no, "R8", "type checking switched off on this line"))
        if re.search(r"eslint-disable|#!?\[allow\(", s):
            out.append((no, "R10", "warning suppressed: fix the code instead"))
    return out


def scan_line(s, lang, depth, code, offset):
    # Findings for one line of blanked-out code. depth: brace depth at the start of the line.
    found, ts, rs = [], lang == "ts", lang == "rs"
    loop = re.search(r"\bfor\s*\(" if ts and re.search(r"\bfor\s*\([^;)]*;", s) else
                     r"\bwhile\s*\(" if ts else r"\bwhile\s+(?!let\b)", s)
    if loop:
        at = offset + loop.end() - 1
        cond = code[at:match_close(code, at) + 1] if ts else code[at:code.find("{", at)]
        cond = cond.split(";")[1] if cond.count(";") == 2 else cond  # for (init; cond; step)
        search = re.compile(r"\.(%s)\(" % "|".join(SEARCHES))
        parts = re.split(r"&&|\|\|", cond)  # a bound is a < or > comparison that does not compare a search
        if not any(BOUND.search(p) and not search.search(p) for p in parts):
            found.append(("R2", "search loop: the bound (the text shrinks each turn) is not visible"
                          if search.search(cond) else "loop condition has no visible bound (no < or > comparison)"))
    for pattern, msg in ((ts and r"\bdo\s*\{", "do-while: the bound is not at the top of the loop"),
                         (rs and r"\bloop\s*\{", "loop {} has no bound: use for/while with a limit"),
                         (rs and r"\bwhile\s+let\b", "while let: the bound is not visible"),
                         (rs and r"\bfor\b.*\bin\b.*\.\.\s*\{|\.cycle\(\)|\brepeat\(", "endless range or iterator")):
        found += [("R2", msg)] if pattern and re.search(pattern, s) else []
    if ts and depth == 0:
        m = re.match(r"\s*(export\s+)?const\s+\w+\s*(:[^=]*)?=\s*(\[|\{|new\s+(Map|Set|Array|WeakMap)\b)", s)
        after = code[match_close(code, offset + m.end() - 1) + 1:][:20] if m and m.group(3) in "[{" else ""
        if re.match(r"\s*(export\s+)?(let|var)\b", s):
            found.append(("R6", "module-level let/var: module level holds constants only"))
        elif m and "Object.freeze(" not in s and not re.match(r"\s*as\s+const\b", after):
            found.append(("R6", "module-level mutable container: freeze it or add `as const`"))
        elif re.match(r"\s*(export\s+)?const\s+\w+\s*=\s*/_/[a-z]*[gy]", s):
            found.append(("R6", "module-level regex with g or y flag keeps lastIndex state between calls"))
    if rs and re.match(r"\s*(pub\s+)?static\s+mut\b|.*\b(thread_local|lazy_static)!", s):
        found.append(("R6", "mutable static: module level holds constants only"))
    elif rs and re.match(r"\s*(pub\s+)?static\b.*\b(Mutex|RwLock|RefCell|Cell|Atomic\w*|Once\w*|Lazy\w*)\b", s):
        found.append(("R6", "static with interior mutability is module-level state"))
    checks = ((ts, r"\.catch\(\s*\(?\w*\)?\s*=>\s*(\{\s*\}|undefined|null)", "R7", "empty catch: error swallowed"),
              (ts, r"(?<!\.)\bany\b", "R8", "`any` switches off type checking"),
              (ts, r"\bas\s+unknown\s+as\b|\beval\s*\(|\bnew\s+Function\s*\(", "R8", "type escape or dynamic code"),
              (ts, r"(?<=[\w)\]])!(?!=)", "R9", "non-null assertion `!`: check the value instead"),
              (rs, r"macro_rules!", "R8", "macro_rules!: write a plain function"),
              (rs, r"\bunsafe\b", "R9", "unsafe block"),
              (rs, r"\b(RefCell|Cell|UnsafeCell)\b", "R9", "interior mutability: review who changes this and when"))
    found += [(rule, msg) for on, pattern, rule, msg in checks if on and re.search(pattern, s)]
    found += [("R7", msg + ": return Err or handle it") for pattern, msg in RS_ERRORS if rs and re.search(pattern, s)]
    return found


def check_file(path):
    text, lang = path.read_text(encoding="utf-8"), path.suffix[1:]
    driver = path.parent.name == "test"
    found = check_py(text, driver) if lang == "py" else check_c_like(text, lang, driver)
    lines = text.split("\n")
    found += [(i, "M1", "line is %d characters (limit %d)" % (len(s), MAX_LINE))
              for i, s in enumerate(lines, 1) if len(s) > MAX_LINE]
    allows, out, used = {}, [], []
    for i, m in ((i, ALLOW.search(s)) for i, s in enumerate(lines, 1)):
        if m and not m.group(2):
            out.append((i, "ALLOW", "rule: allow needs `because <reason>`; ignored"))
        elif m:
            allows[i] = (set(re.findall(r"[RM]\d+", m.group(1))), m.group(2).strip())
    for line, rule, msg in sorted(set(found)):
        allow = next((allows[k] for k in (line, line - 1) if k in allows and rule in allows[k][0]), None)
        (used if allow else out).append((line, rule, allow[1] if allow else msg))
    size = len(lines) - (lines[-1] == "")
    notes = [(1, "M3", "file is %d lines (aim for %d or fewer)" % (size, MAX_FILE))] if size > MAX_FILE else []
    return out, notes, used


def lint(files):
    found, rel = [], [str(f.relative_to(ROOT)) for f in files]
    py, ts = [f for f in rel if f.endswith(".py")], [f for f in rel if f.endswith(".ts")]
    if py:
        found += parse(run(["ruff", "check", "--isolated", "--no-cache", "--select", "E,F,B,PLE", "--line-length",
                            "120", "--output-format", "concise"] + py).stdout, r"^(\S+?):(\d+):\d+: (.*)$", "ruff")
    tsc = ROOT / ".build" / "ts" / "node_modules" / ".bin" / "tsc"
    if ts and not tsc.exists():
        found.append(("tools/typecheck_ts.sh", 1, "R10", "tsc missing: run sh tools/typecheck_ts.sh once"))
    elif ts:  # the flags of tools/typecheck_ts.sh, plus four that cost nothing today
        argv = [str(tsc), "--noEmit", "--strict", "--noImplicitReturns", "--noFallthroughCasesInSwitch",
                "--noUnusedLocals", "--noUnusedParameters", "--target", "es2023", "--lib", "es2023,dom", "--module",
                "esnext", "--moduleResolution", "bundler", "--allowImportingTsExtensions", "--erasableSyntaxOnly",
                "--skipLibCheck", "--types", "node", "--typeRoots", ".build/ts/node_modules/@types"]
        found += parse(run(argv + ts).stdout, r"^(\S+?)\((\d+),\d+\): error (.*)$", "tsc")
    env = dict(os.environ, CARGO_TARGET_DIR=str(ROOT / ".build" / "rust-target"))
    for func in sorted({Path(f).parent.parent if Path(f).parent.name == "test" else Path(f).parent
                        for f in rel if f.endswith(".rs")}):
        pkg = ROOT / ".build" / "rust" / func.as_posix().replace("/", "__")
        if not (pkg / "Cargo.toml").exists():
            found.append((func.as_posix(), 1, "R10", "no Rust package: run tools/run_tests.py once"))
            continue
        proc = run(["cargo", "clippy", "--quiet", "--message-format", "short", "--", "-D", "warnings"], pkg, env)
        found += parse(proc.stderr, r"^(\S+?\.rs):(\d+):\d+: (?:error|warning): (.*)$", "clippy")
    return sorted(set((os.path.relpath(os.path.normpath(os.path.join(ROOT, p)), ROOT), n, r, m)
                      for p, n, r, m in found))


def run(argv, cwd=ROOT, env=None):
    return subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True)


def parse(output, pattern, tool):
    return [(m.group(1), int(m.group(2)), "R10", tool + ": " + m.group(3))
            for m in re.finditer(pattern, output, re.M) if "aborting due to" not in m.group(3)]


def collect(args):
    if not args:
        return sorted(ROOT.glob("[0-9]*/*/*.*")) + sorted(ROOT.glob("[0-9]*/*/test/driver.*"))
    files = []
    for p in (ROOT / a for a in args):  # an absolute argument replaces ROOT
        files += [p] if p.is_file() else sorted(f for f in p.rglob("*") if "node_modules" not in f.parts)
    return files


def main():
    args = [a for a in sys.argv[1:] if a != "--lint"]
    files = [f.resolve() for f in collect(args) if f.suffix in (".py", ".ts", ".rs")]
    findings, notes, allowed = [], [], []
    for f in files:
        rel = f.relative_to(ROOT).as_posix() if f.is_relative_to(ROOT) else str(f)
        out, note, used = check_file(f)
        findings += [(rel, n, r, m) for n, r, m in out]
        notes += [(rel, n, r, m) for n, r, m in note]
        allowed += [(rel, n, r, "allowed because " + reason) for n, r, reason in used]
    if "--lint" in sys.argv:
        findings += lint([f for f in files if f.is_relative_to(ROOT)])
    for path, line, rule, msg in findings + notes + allowed:
        print("%s:%d: %s %s" % (path, line, rule, msg))
    print("\n%d finding(s), %d note(s), %d allow(s) honoured, %d file(s)"
          % (len(findings), len(notes), len(allowed), len(files)))
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
