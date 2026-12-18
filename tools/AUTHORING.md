# How to write a function for this project

Read this whole file before writing anything. `02-context/compact/` is the worked
example: copy its shape. `00-start-here/client/` is the model client every driver uses.

## What this project is

A reference of the building blocks of AI coding agents (compaction, side
questions, checkpoints, permission rules, ...). One function per directory. Each
has a write-up and the same implementation in Python, TypeScript and Rust, all
passing the same test cases.

It is **independent reference code**. It is not the source code of Claude Code,
Codex CLI or any other product, and must never claim to be. Describe what real
tools do only from their public documentation, with a link, and say "documented
as" rather than "works like". Where the docs are silent, say it is our design.

Readers are developers and students who want to build their own agent on any
model, including small local ones. Every file must be something they can copy
into their own project and call.

## Directory layout

    NN-group/function-name/
      README.md            the page for people: short (see "The README" below)
      llms.txt             the full detail, for AI assistants (see "llms.txt" below)
      function_name.py     file stem = directory name with - replaced by _
      function_name.ts
      function_name.rs
      test/
        scenarios.json     test cases shared by all three languages
        driver.py          tiny adapters: scenario input -> function call -> JSON
        driver.ts
        driver.rs
        runs/<model>.json  real-model run logs, written by tools/run_tests.py --live --write-verified
      VERIFIED             written by tools/run_tests.py, never by hand

## Versions

Code must run on Python 3.11, Node 22 and Rust 1.88, the oldest versions the site states. Python 3.10 lacks
`subprocess.Popen(process_group=...)`, and the pinned Rust dependencies need 1.88. The Rust code itself keeps to
Rust 1.75 features: clippy runs with `msrv = "1.75"`, so it flags anything newer. Before raising a minimum, check
the others still pass and update the front page.

## The contract

**Messages** are plain OpenAI chat-format objects, nothing else:

    {"role": "system", "content": "..."}
    {"role": "user", "content": "..."}
    {"role": "assistant", "content": "...", "tool_calls": [
        {"id": "call_1", "type": "function",
         "function": {"name": "read_file", "arguments": "{\"path\":\"a.txt\"}"}}]}
    {"role": "tool", "tool_call_id": "call_1", "content": "..."}

`content` is always a string (`""` when empty). `tool_calls` is present only when
non-empty. `arguments` is a JSON **string** and may be malformed; code that needs
the values must parse it and handle failure.

**Tools** are OpenAI tool definitions:
`{"type": "function", "function": {"name", "description", "parameters": {JSON Schema}}}`.

**The model** is a function passed in as an argument, never imported:

    Python      llm(messages, tools=None) -> reply
    TypeScript  (messages: Message[], tools?: Tool[]) => Promise<Reply>
    Rust        &dyn Fn(&[Value], &[Value]) -> Result<Value, String>     (empty slice = no tools)

In Rust, name that type once at the top of the file and use the name:
`pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;`

    reply = {
      "message": assistant message as above,
      "usage": {"prompt_tokens": int, "completion_tokens": int} or null,
      "finish_reason": "stop" | "tool_calls" | "length" | ...,
      "reasoning": "..."
    }

`usage` can be null (some servers do not report it); code that needs a token
count must fall back to an estimate. When there are no tools, pass `None` /
`null` / an empty slice; the client then leaves `tools` out of the request.

Anything else a function needs (a clock, an id generator, a directory, a tool
runner, another function from this project) is also passed in as an argument.
Function files import only the standard library (Rust: `serde_json` only; file
system and process work use `std`). **No function file imports another file from
this project.** Small helpers are repeated on purpose so each file stands alone.

## Rules that keep the three languages identical

The test runner compares the JSON output of all three languages against the same
expected value, and compares every request they send to the model. So:

1. **Same prompts, byte for byte.** Prompt text, error messages and any text
   written into messages must be identical in the three files.
2. **Text lengths and slices are in Unicode code points.**
   Python `len(s)`, `s[:n]`. TypeScript `Array.from(s).length`,
   `Array.from(s).slice(0, n).join("")`. Rust `s.chars().count()`,
   `s.chars().take(n).collect::<String>()`. Never slice by bytes or UTF-16 units.
3. **Token estimates are `ceil(utf8_bytes / 4)`.**
   Python `(len(s.encode("utf-8")) + 3) // 4`. TypeScript
   `Math.ceil(new TextEncoder().encode(s).length / 4)`. Rust `s.len().div_ceil(4)`.
4. **JSON written into text is compact, keeps key order, and does not escape
   non-ASCII.** Python `json.dumps(x, separators=(",", ":"), ensure_ascii=False)`.
   TypeScript `JSON.stringify(x)`. Rust `serde_json::to_string(&x)` (the test
   build enables `preserve_order`). Do not put floating-point numbers in
   scenarios; the languages print them differently.
5. **Deterministic.** No clocks, random numbers, environment variables, or
   unordered iteration inside a function. Sort directory listings. Take ids and
   timestamps as arguments.
6. **Errors.** Python raises a small exception class defined in the file,
   TypeScript throws `Error`, Rust returns `Err(String)`. The message text is part
   of the contract and starts with the function name, e.g.
   `compact: the model returned an empty summary`. Errors from `llm` propagate
   unchanged.
7. **Never mutate the input.** Return new lists/objects.
8. **Do not produce two user messages in a row** or leave a tool result without
   its assistant `tool_calls` message. Some chat templates reject both.

## Code style

Lean. As compact, linear and simple as the job allows, in all three languages.

- **Short.** Aim for 60 to 150 lines per file and stay under 200; 300 is the
  hard limit. No function over 60 lines of code. Fewer lines
  through simpler logic, never through cramming: no minified code, no clever
  one-liners, no lines over 120 characters.
- **Linear.** One public entry point that reads top to bottom. Early returns
  instead of nesting. Inline a helper that is used once and is under five lines.
  No classes where a function will do, no options nobody asked for, no
  abstraction layers, no defensive code for cases that cannot happen.
- **Fast.** One pass over the messages where one pass is enough. Dictionary or
  hash-map lookups, not repeated scans. Do not copy lists or strings you do not
  change. Nothing quadratic in the length of the conversation.
- **Comments.** Python uses `#` comments only: no docstrings and no
  triple-quoted strings as comments (triple quotes are for real multi-line
  string values such as prompts). The file starts with a `#` header of at most
  ten lines: one line saying what it does, a usage example of two to four lines,
  one line on arguments and result, and the line
  `Independent reference code. Not the source of any product.`
  TypeScript and Rust headers follow the same shape with `//`.
- Number the steps in comments (`# 1. Split ...`) so they match the pseudocode
  in the README, step for step. Other comments say why, in one line, and name
  the local-model quirk when that is the reason.
- The three files are parallel: same steps, same order, same names (allowing
  for each language's naming style).
- TypeScript: declare the few types you need at the top of the file. It must run
  with plain `node file.ts` (Node 24 type stripping): erasable syntax only, so no
  `enum`, no `namespace`, no parameter properties; relative imports (drivers only)
  end in `.ts`. It must also pass `sh tools/typecheck_ts.sh` (strict).
- Rust: `serde_json::Value` for messages, plain functions, `Result<_, String>`.
  No `unwrap()` on data that came from the model or the caller. No warnings.

## The rules (adapted from NASA/JPL's "Power of Ten")

Holzmann's ten rules for flight software (IEEE Computer, June 2006), adapted to
three languages with garbage collection or a borrow checker. They do not make
code flawless; they make it simple enough for a tool and a reader to check.
`python3 tools/check_rules.py --lint` must print `0 finding(s)`.

| Rule | What it means here | Checked by |
|---|---|---|
| R1 | No recursion, direct or through another function in the file. | checker |
| R2 | Every loop walks a finite collection or compares a counter with a limit in its condition. No `while True`, `loop {}`, `for (;;)`. | checker |
| R3 | Nothing grows without limit from model, tool or server output: clip it or cap it. | review |
| R4 | No function over 60 lines of code (blank and comment lines not counted). | checker |
| R5 | A public function rejects an argument whose bad value would silently give a wrong answer (a negative size, a zero limit). Properties that must always hold are checked by the test runner on every case. | review, runner |
| R6 | Module level holds constants only. Python: tuples and strings, not lists; a dict only as a read-only table with an allow comment. TypeScript: `as const`. A tool definition that callers will put in their own list is returned by a function, fresh each time. | checker |
| R7 | Every error is handled or passed on. No `except: pass`, no empty `catch`, no Rust `unwrap()`, `expect()`, `let _ =` or `panic!`. | checker |
| R8 | Nothing that hides code from the reader or the type checker: no `eval`, `getattr`, `any`, `@ts-ignore`, `macro_rules!`. | checker |
| R9 | No Rust `unsafe`, no TypeScript non-null `!`. Passing the model and tool runners in as functions is the contract and is allowed. | checker |
| R10 | Zero findings from ruff, strict `tsc` and `cargo clippy -D warnings`. No suppression comments. | checker `--lint` |

When the code is right and the checker cannot see why, say why on that line or
the line before, in the language's comment style:

    # rule: allow R2 because each turn removes one tag, so the text shrinks

An allow without `because <reason>` is itself a finding. Keep allows rare: fix
the code first.

What the test runner checks on every scripted case, whatever the function:
the three languages give exactly the expected output, files and model requests;
every request sent to the model is a well-formed conversation; every error names
the function that raised it; every scripted reply is used; nothing is written
outside the working directory.

Python and TypeScript drivers also check rule 7 of the previous list: copy the
input before the call, compare after it, and print
`{"error": "driver: the function changed its input"}` if it differs. (In Rust
the compiler enforces it: inputs are passed by shared reference.)

## Drivers

A driver reads one JSON object (the scenario's `input`) on stdin and prints
exactly one JSON object on stdout: `{"result": ...}` or `{"error": "message"}`.
It exits 0 in both cases. Keep it tiny; logic belongs in the function file.

- `driver.py`: adds the function directory and `00-start-here/client` to
  `sys.path`, builds the model with `from_env()`.
- `driver.ts`: imports `../function_name.ts` and
  `../../../00-start-here/client/llm.ts`; reads stdin with `readFileSync(0, "utf8")`.
- `driver.rs`: declares the function file itself with
  `#[path = "../function_name.rs"] mod function_name;` and exposes
  `pub fn run(input: &Value, llm: &dyn Fn(&[Value], &[Value]) -> Result<Value, String>) -> Result<Value, String>`.
  The runner generates `main.rs` around it. To use another function from the
  project in a driver, add another `#[path = "../../other/other.rs"] mod other;`.

Drivers may wire several functions together (for example, pass `compact` into
`auto_compact`). Function files may not.

If a function calls tools, the driver supplies fake deterministic tools described
by the scenario input (for example a table of `{"read_file": {"a.txt": "..."}}`),
identical in all three drivers.

For file-system functions the runner creates a temporary directory per case,
writes the scenario's `files` into it, runs the driver with that directory as the
working directory, and replaces the string `$WORKDIR` in the input with its path.
Paths in output are turned back into `$WORKDIR` before comparison.

## scenarios.json

    {
      "function": "compact",
      "scenarios": [                         scripted model, exact comparison
        {
          "name": "what this case proves, as a sentence",
          "input": { ... },                  given to the driver on stdin
          "files": {"a.txt": "..."},         optional: files created in the work directory
          "links": {"l.txt": "../x.txt"},    optional: symbolic links (name -> target) created there
          "langs": ["py", "ts"],             optional: the case applies to these languages only
                                             (a negative size cannot be written in Rust's usize)
          "replies": [ ... ],                what the fake model says, in order
          "expect": {"result": ...},         exact driver output (or {"error": "..."})
          "expect_files": {"a.txt": "..."},  optional: every file in the work directory afterwards
          "expect_requests": [{"messages": [...], "tools": [...]}]   what was sent to the model
        }
      ],
      "live": [                              real model, behaviour checks, run N times
        {
          "name": "...",
          "input": { ... },
          "files": { ... },
          "checks": [{"path": "result.messages.1.content", "op": "contains", "value": "8443"}]
        }
      ]
    }

Reply forms (see `00-start-here/fake-server/fake_server.py`):
`{"content": "..."}`, `{"tool_calls": [{"name": "...", "arguments": {...}}]}`,
`{"content": "...", "usage": {"prompt_tokens": 900, "completion_tokens": 40}}`,
`{"status": 500, "error": "..."}`, `{"raw_message": {...}}`.

Every scripted reply must be consumed, and every model request must have a reply,
or the case fails.

Checked on every scripted case, whatever the function: every request sent to the
model must be a well-formed conversation. Known roles only, every tool result
right after the call it answers, no two user messages in a row, no tool call left
unanswered at the end. A case that feeds a broken conversation in on purpose
(to test a repair function, say) sets `"allow_invalid_request": true`.

Live check paths start at `result`, `error` or `files`; list items are addressed
by number (`result.messages.0.role`), and a file by its whole name
(`files.src/config.py`). Ops: `equals`, `not_equals`, `contains`,
`not_contains`, `contains_i`, `matches` (regex), `lte`, `gte`, `len_lte`,
`len_gte`, `len_equals`, `absent`. Check behaviour (the right tool was called, the
file ended up right, the planted fact survived), never exact wording. Write live
cases a 4B-parameter model can realistically pass; keep prompts short and tools
few. Assume a 16,000-token context window.

### Writing the cases

1. Write `name`, `input`, `files`, `replies` by hand. Aim for 8 to 15 scripted
   cases: the normal path, every branch, every error, empty input, one case with
   non-ASCII text (`naïve café 😀 日本語`), and each local-model quirk you handle.
2. Get the Python version right first, then record what it does:
   `python3 tools/run_tests.py NN-group/function-name --lang py --record`
3. **Read every recorded `expect` and `expect_requests` and confirm it is what the
   design says should happen.** Recording a bug makes it the standard. Fix the
   code and re-record (delete the `expect*` keys of the case first) until right.
4. Port to TypeScript and Rust until this prints `all passed`:
   `python3 tools/run_tests.py NN-group/function-name`
   Then `sh tools/typecheck_ts.sh`.
   Never change `expect` to make a port pass; fix the port.

## The README

The page people use. It is help for developers who are building their own agent
or chatbot and want a working part to drop in, not a lesson. A reader new to the
idea must still be able to follow it top to bottom, so aim for **900 to 1,100
words** of prose, not counting the flowchart, pseudocode and code blocks. Each
section opens with a sentence or two that explains, before any bullets; steps and
decisions give their reasons in full sentences. Explain a term in a few words the
first time it appears. No marketing words, no emoji, no "simply" or "just", no
exercises, no "you will learn". Copy the shape of `02-context/compact/README.md`
exactly, including the `{lines N-M}` reference at the end of each Algorithm step.

**No colon inside a sentence.** Join two parts of a sentence with a comma, "so",
"because" or "which", or write two sentences, and introduce a short list with
"such as". A colon belongs only after a bold label, in "Known as:", in code, and
at the end of a line that comes right before a list or code block.

**Sentence case after a label.** A bold label that ends in a colon or full stop
is followed by a capital letter: `**Copy one file:** Each function ...`, never
`**Copy one file:** each function ...`.

Markdown, plus three extras the site builder understands:

- `==important words==` renders with a yellow highlight. Use it on the two to
  four phrases a reader must not miss on the page, never on whole sentences.
- A fenced block marked `flowchart` is drawn as a flowchart.
- A fenced block marked `pseudocode` renders as numbered textbook pseudocode.

The first sentence is quoted alone in three places: under the title, as the page's
search description, and in the front-page listing. So it names its subject and is true
on its own. The "Known as" line lists the names people search for, with where each is
used in brackets; only real names. The build adds the "Updated ... Tested ..." line,
the previous/next links, and links from a function's name in `code` to its page.

Write statements that carry their own subject ("The one-line assistant reply
(pseudocode line 12) prevents two user messages in a row", not "Line 12 prevents
it"), give every measured number its conditions (model, server, date), and mark
example numbers as examples. No FAQ blocks, summary boxes or keyword lists.

Sections, in this order, with these exact headings:

    # function-name

    `function-name` does what, to what, and why.     (one sentence, at most 24 words)

    Known as: `/compact` (Claude Code, Codex CLI), context compaction.

    ## What it does          2 or 3 bullets; a tiny before/after example if it helps
    ## The problem           2 or 3 bullets, specific: what breaks without this
    ## Flowchart             one flowchart block: the whole function at a glance
    ## Algorithm             4 to 7 numbered steps in plain words: **Name.** One line.
    ## Pseudocode            the pseudocode block, then nothing or up to 3 short notes
    ## Key decisions         bullets: **The question?** What we chose, and why, in one or two lines
    ## Code
    {{code}}
    ## Use it                a complete usage example in Python, 12 lines or fewer
    ## On local models       bullets: **What goes wrong.** What the code does about it
    ## How it was tested
    {{verified}}
    ## In real tools         bullets: tool, what its public docs or source say, link

`{{code}}` and `{{verified}}` are filled in by the site builder; write them on a
line of their own. Do not paste the code into the README. The three views must
agree: the flowchart boxes, the algorithm steps and the pseudocode lines describe
the same steps in the same order, at three levels of detail.

A directory with several public functions gives the flowchart and algorithm for
the main one (and a second flowchart only if another function has real branching),
and a pseudocode block for each.

### The flowchart

A simple chart a reader takes in at a glance: 6 to 12 boxes, the main path
straight down, early exits and extra steps branching to the right. One line per
box, top to bottom:

    ```flowchart
    start: COMPACT(messages, llm)
    step: Split into system, old and recent messages
    if: Nothing old to summarise? | yes: end: Return the messages unchanged
    step: Ask the model for a summary: one fresh request, no tools
    if: Summary empty? | yes: end: Error
    if: Next message from the user, or none? | yes: step: Add a one-line assistant reply
    end: Return system + summary + recent
    ```

- `start:` and `end:` are rounded boxes, `step:` a rectangle, `if:` a diamond.
- `if: Question? | yes: end: Text` sends the "yes" answer right to an end box;
  "no" carries on down. Use `no:` to branch on the other answer.
- `if: Question? | yes: step: Text` is an extra step on the right that joins the
  main line again below.
- Loops: put `loop:` on the line before the first box of the loop and `again:`
  after its last box (an arrow goes back up to the top of the loop).
  `if: More items? | no: exit` at the top of a loop leaves it and carries on with
  the box after `again:`. `if: Q? | yes: step: Text | again` is a side step that
  goes back to the top of the loop (a "continue"). One loop at a time; no nesting.
  A loop that ends the function needs no `exit`: its exits are `end:` branches.
- Keep the text short and plain: about 60 characters for a step, 40 for a
  question (it has to fit in the diamond), 50 for a side box. Words, not code.
- Build the site page to look at it: `uv run -q tools/build_site.py`, then open
  `_site/<your directory>/index.html` (the chart is an inline SVG).

### The pseudocode

This is the most important part of the page. It must be a real algorithm that
someone could implement from, in textbook style, not a description:

    ```pseudocode
    COMPACT(messages, llm, focus, keep_last)
    1  s ← number of leading system messages
    2  c ← max(s, length(messages) − keep_last)
    3  while s < c < length(messages) and messages[c].role = "tool" do
    4      c ← c − 1                          ▷ keep each tool result with its call
    5  if c = s then return messages           ▷ nothing to summarise
    ```

- First line: `NAME(arguments)` in capitals. Then numbered lines.
- `←` for assignment, `=` and `≠` for comparison, `▷` before a comment.
- No line longer than 84 characters, comment included, or it runs out of the box
  on the page.
- Keywords in lower case: `if then else`, `while do`, `for each ... in ... do`,
  `return`, `error`, `and or not`. Indent the body four spaces; no `end if`.
- Name helper procedures in capitals (`RENDER(old)`) and give each its own block
  only if it is not obvious.
- 10 to 30 lines. It covers every branch the code has, in the same order as the
  numbered steps in the code.
- When other sections point at a line, say "pseudocode line 12".

Only state facts about real products that you have read in their public docs or
source in this session or that are given to you in your brief. If unsure, leave
it out.

## llms.txt

The full detail, written for an AI assistant that is asked to use or adapt this
function. Everything that was cut from the README for brevity belongs here.
Plain Markdown, terse and exact, no word limit, with these sections:

    # function-name
    > One sentence. Independent reference code, not the source of any product.

    ## Signatures            Python, TypeScript, Rust: exact, with defaults
    ## Inputs and outputs    every argument and every field of the result
    ## Behaviour             numbered rules covering every branch and edge case
    ## Errors                every error, with its exact message text
    ## Integration           what the caller must do before and after; how it
                             combines with the other functions in this project
    ## Design rationale      the reasoning behind each decision, at full length
    ## Local-model notes     each quirk handled, with what was observed
    ## Files                 what each file in the directory is

## Checklist

Work in this order. Do not skip a step.

1. Design the function: its inputs, outputs, every exit and every error. Decide
   what it does about each local-model quirk that touches it. Keep it small: each
   language file should be under about 200 lines (300 is the hard limit). If it
   is growing past that, leave a feature out and say so in the README.
2. Write the Python version and its driver.
3. Write the scripted scenarios and the live cases; record; review every recorded
   expectation by eye.
4. Port to TypeScript and Rust. `python3 tools/run_tests.py <dir>` must print
   `all passed` for all three languages.
5. `sh tools/typecheck_ts.sh <dir>` must pass, and
   `python3 tools/check_rules.py --lint <dir>` must print `0 finding(s)`
   (the rules above, plus ruff, tsc and clippy).
6. Read the three files side by side once more: same steps, same comments, same
   names (allowing for each language's naming style).
7. `python3 tools/run_tests.py <dir> --write-verified` to write `VERIFIED`. Each
   result there carries a source hash of the three code files, the drivers and
   `scenarios.json`. Change any of them and the plain test run fails until you
   write `VERIFIED` again; real-model runs keep the hash they ran on, and the page
   marks them as run on an earlier version until they are repeated.
8. Write the README and llms.txt last, so they describe what the code really does.

Stay inside your own function directory. Do not edit `tools/`, the client, or
another function; if one of them is wrong or limiting, report it instead.
