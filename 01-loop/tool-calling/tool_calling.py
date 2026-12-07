# tool_calling - run the tool calls in an assistant message and return one tool message per call.
#
#   handlers = {"read_file": lambda args: open(args["path"]).read()}
#   messages += [reply["message"]] + run_tool_calls(reply["message"], tools, handlers)
#
# tools: the definitions sent to the model. handlers: tool name -> function(args dict) -> str.
# Raises only for max_result_chars < 1: every other problem becomes that call's content, so the model can fix it.
# Independent reference code. Not the source of any product.

import json
import re

EMPTY_RESULT = "(no output)"
PREVIEW_CHARS = 200
HEX = "0123456789abcdefABCDEF"
WHOLE_NUMBER = re.compile(r"^-?[0-9]{1,15}$")  # short enough to be exact in every language
# rule: allow R6 because this table is only read
ARTICLES = {"string": "a string", "number": "a number", "integer": "an integer",
            "boolean": "a boolean", "array": "an array", "object": "an object"}
# rule: allow R6 because this table is only read
KINDS = {type(None): "null", bool: "a boolean", int: "a number", float: "a number",
         str: "a string", list: "an array", dict: "an object"}  # how error messages name a JSON value


class ToolCallingError(Exception):
    pass


def run_tool_calls(message, tools, handlers, max_result_chars=8000):
    if type(max_result_chars) is not int or max_result_chars <= 0:
        raise ToolCallingError("tool_calling: max_result_chars must be a positive integer")
    schemas = {}  # tool name -> JSON Schema of its parameters
    for tool in tools or []:
        function = tool.get("function") or {}
        parameters = function.get("parameters")
        schemas[function.get("name")] = parameters if isinstance(parameters, dict) else {}
    available = ", ".join(name for name in schemas if name in handlers) or "none"

    results = []
    for call in message.get("tool_calls") or []:
        function = call.get("function") or {}
        content = run_one(function.get("name") or "", function.get("arguments"), schemas, handlers, available)
        # 6. Never send empty content (some chat templates reject it), and keep it short.
        content = content or EMPTY_RESULT
        if len(content) > max_result_chars:
            # Keep the start and the end: errors and test summaries are usually last.
            head, tail = (max_result_chars + 1) // 2, max_result_chars // 2
            content = (content[:head] + "\n[... " + str(len(content) - max_result_chars)
                       + " characters not shown. Ask for a smaller part if you need them.]\n"
                       + content[len(content) - tail:])
        results.append({"role": "tool", "tool_call_id": call.get("id") or "", "content": content})
    return results


def run_one(name, raw, schemas, handlers, available):
    # 1. The tool must be defined and have a handler.
    if name not in schemas or name not in handlers:
        return ('Error: there is no tool named "' + name + '". Available tools: ' + available
                + ". Call one of these by its exact name.")
    properties = schemas[name].get("properties")
    properties = properties if isinstance(properties, dict) else None
    required = schemas[name].get("required")
    required = required if isinstance(required, list) else []

    def error(problem, fix="the arguments as one JSON object"):
        # Every argument error lists the expected parameters, so the model can rebuild the whole call.
        listed = [key + " (" + type_of(spec) + (", required" if key in required else "") + ")"
                  for key, spec in (properties or {}).items()]
        expected = "\nExpected parameters: " + ", ".join(listed) + "." if listed else ""
        return "Error: the arguments for " + name + problem + expected + "\nCall " + name + " again with " + fix + "."

    # 2. Parse the arguments. Repairs: empty -> {}, and JSON encoded twice -> decode again.
    args = raw
    if raw is None or (isinstance(raw, str) and raw.strip() == ""):
        args = {}
    elif isinstance(raw, str):
        try:
            args = parse_json(raw)
        except ValueError:
            try:
                args = parse_json(repair_strings(raw))  # second chance, see repair_strings
            except ValueError:
                return error(" are not valid JSON: " + preview(raw))
        if isinstance(args, str):
            try:
                args = parse_json(args)
            except ValueError:  # rule: allow R7 because a plain string is kept and reported as "not an object" below
                pass

    # 3. The arguments must be an object.
    if not isinstance(args, dict):
        return error(" must be a JSON object, not " + KINDS.get(type(args), "an object") + ".")

    # 4. Check them against the schema, all problems at once, making the small repairs it allows.
    fixed, problems = check_arguments(args, properties, required)
    if problems:
        return error(" have problems:\n- " + "\n- ".join(problems), "corrected arguments")

    # 5. Run the handler. A failure is reported to the model, not raised.
    try:
        return handlers[name](fixed)
    except Exception as e:
        return ("Error: the tool " + name + " failed: " + (str(e) or "(no message)")
                + "\nFix the problem or try a different approach.")


def check_arguments(args, properties, required):
    # null for an optional parameter means "not given": small models often send "offset": null.
    fixed = {key: value for key, value in args.items() if value is not None or key in required}
    problems = ['missing required parameter "' + key + '"' for key in required
                if isinstance(key, str) and key not in args]
    if properties is None:
        return fixed, problems  # no properties listed: accept any keys
    for key, value in list(fixed.items()):
        if key not in properties:
            # Rejected, not ignored: a misspelt optional parameter would otherwise vanish silently.
            problems.append('unknown parameter "' + key + '"')
            continue
        spec, wanted = properties[key], type_of(properties[key])
        # Small models often quote numbers and booleans. Undo that when the schema is clear.
        if isinstance(value, str) and wanted in ("integer", "number") and WHOLE_NUMBER.match(value):
            value = fixed[key] = int(value)
        elif wanted == "boolean" and value in ("true", "false"):
            value = fixed[key] = value == "true"
        got = KINDS.get(type(value), "an object")
        whole = got == "a number" and (isinstance(value, int) or value.is_integer())
        if wanted in ARTICLES and got != ARTICLES[wanted] and not (wanted == "integer" and whole):
            problems.append('"' + key + '" must be ' + ARTICLES[wanted] + ", not " + got)
        elif isinstance(spec, dict) and isinstance(spec.get("enum"), list):
            # Compare as JSON text, so true is not 1 and the three languages agree.
            choices = [compact_json(v) for v in spec["enum"]]
            text = compact_json(value)
            if text not in choices:
                problems.append('"' + key + '" must be one of ' + ", ".join(choices) + ", not " + preview(text))
    return fixed, problems


def type_of(spec):
    # The type a parameter's schema names, or "any" when it names none (or a list of types).
    return spec["type"] if isinstance(spec, dict) and isinstance(spec.get("type"), str) else "any"


def repair_strings(text):
    # Inside string literals only: escape raw newlines, returns and tabs, and double a backslash
    # that starts an invalid escape (a regex's \d, a Windows path). A valid document never changes.
    out, inside, i = [], False, 0
    while i < len(text):
        c = text[i]
        if c == "\\" and inside:
            after = text[i + 1:i + 2]
            hex4 = text[i + 2:i + 6]
            if (after and after in '"\\/bfnrt') or (after == "u" and len(hex4) == 4 and all(h in HEX for h in hex4)):
                out.append(c + after)
                i += 2
                continue
            c = "\\\\"
        elif c == '"':
            inside = not inside
        elif inside:
            c = {"\n": "\\n", "\r": "\\r", "\t": "\\t"}.get(c, c)
        out.append(c)
        i += 1
    return "".join(out)


def parse_json(text):
    # json.loads, but strict like JSON.parse: NaN and Infinity are not JSON.
    def reject(constant):
        raise ValueError("not JSON: " + constant)
    return json.loads(text, parse_constant=reject)


def compact_json(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def preview(text):
    # Quote at most PREVIEW_CHARS characters of what the model sent.
    return text if len(text) <= PREVIEW_CHARS else text[:PREVIEW_CHARS] + "..."
