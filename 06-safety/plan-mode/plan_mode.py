# plan_mode - keep an agent to read-only research until the user approves its plan.
#
#   state = {"mode": "planning"}
#   r = plan_mode(state, tools, ["read_file", "grep"])            # r["tools"]: read-only tools + present_plan
#   r = plan_mode(r["state"], tools, ["read_file", "grep"], call=tool_call)     # each call the model makes
#   r = plan_mode(r["state"], tools, ["read_file", "grep"], approve=True)       # after action "ask"
#
# Returns {"state", "tools", "action": none|run|reply|ask, "message": tool message or None}; inputs unchanged.
# Independent reference code. Not the source of any product.

import json

PRESENT_PLAN = "present_plan"
ALIASES = ("present_plan", "exit_plan_mode", "exitplanmode", "submit_plan")  # names learnt from other tools
BLANK = " \t\r\n"  # trimmed from plans and feedback; the same four characters in every language
MODES = ("planning", "review", "normal")
PLAN_KEYS = ("plan", "steps", "content", "text")  # "plan" first; the rest are small-model slips
DESCRIPTION = (
    "Present your plan to the user for approval. Plan mode is on, so until the user approves a plan you "
    "can only use read-only tools. Research first. When you know what to do, call this with the whole plan "
    "as numbered steps that name the files to change and the commands to run. The user will approve it "
    "or tell you what to change."
)
BAD_PLAN = (
    'present_plan needs the whole plan as text in "plan", such as '
    '{"plan": "1. Read config.py\\n2. Add the retry setting\\n3. Run the tests"}.'
)
LONG_PLAN = "The plan is %d characters long, but at most %d are allowed. Shorten it and call present_plan again."
WAITING = "A plan is already waiting for the user's answer, so this one was not presented."
PLAN_OFF = "Plan mode is off, so there is nothing to present. Carry on with the task using the tools you have."
REFUSED = "Plan mode is on, so %s was not run. Until the user approves a plan, you can only use these tools: %s. " \
          "Research with the read-only ones, then call present_plan with your plan."
APPROVED = "The user approved your plan. Plan mode is off and all your tools are available again. " \
           "Carry out the plan now, step by step.\n\nApproved plan:\n"
REJECTED = "The user did not approve the plan. Plan mode is still on, so keep to read-only tools."
NO_REASON = " The user gave no reason. Ask the user what to change, or present a better plan."
FEEDBACK = "\n\nThe user's feedback:\n%s\n\nChange the plan to answer it, then call present_plan again."


class PlanModeError(Exception):
    pass


def plan_mode(state, tools, read_only, call=None, approve=None, feedback="", max_plan_chars=8000):
    # 1. Check the caller's input: a bad state or tool list would silently give the wrong tools.
    if max_plan_chars < 1:
        raise PlanModeError("plan_mode: max_plan_chars must be 1 or more")
    if call is not None and approve is not None:
        raise PlanModeError("plan_mode: pass a tool call or an answer, not both")
    mode, plan, call_id = read_state(state)
    usable = check_tools(tools, read_only)
    allowed = set(read_only)

    # 2. The user's answer to a plan in review becomes the result of its present_plan call.
    action, content, reply_id = "none", None, (call or {}).get("id") or ""
    if approve is not None:
        if mode != "review":
            raise PlanModeError("plan_mode: there is no plan waiting for an answer")
        mode, reply_id = "normal" if approve else "planning", call_id
        content = answer_text(approve, plan, feedback.strip(BLANK))

    # 3. A tool call: present a plan, run a read-only tool, or refuse.
    elif call is not None:
        fn = call.get("function") or {}
        name = fn.get("name") if isinstance(fn.get("name"), str) else ""
        if name.lower() in ALIASES:
            if mode == "normal":
                content = PLAN_OFF  # small models call it again after approval, from habit
            elif mode == "review":
                content = WAITING  # two plans in one message: the first one stands
            else:
                text, content = read_plan(fn.get("arguments"), max_plan_chars)
                if content is None:
                    mode, plan, call_id, action = "review", text, reply_id, "ask"
        elif mode == "normal" or name in allowed:
            action = "run"
        else:
            content = refused_text(name, usable)

    # 4. Build the tool result, and the tools for the next request.
    message = None
    if content is not None:
        action, message = "reply", {"role": "tool", "tool_call_id": reply_id, "content": content}
    next_tools = list(tools) if mode == "normal" else usable + [present_plan_definition()]
    new_state = {"mode": mode, "plan": plan, "call_id": call_id if mode == "review" else ""}
    return {"state": new_state, "tools": next_tools, "action": action, "message": message}


def read_state(state):
    # The mode, the latest plan, and the id of the present_plan call waiting for an answer.
    mode, plan, call_id = state.get("mode"), state.get("plan") or "", state.get("call_id") or ""
    if mode not in MODES:
        raise PlanModeError('plan_mode: state mode must be "planning", "review" or "normal"')
    if mode == "review" and not call_id:
        raise PlanModeError("plan_mode: a state in review needs the call_id of its present_plan call")
    return mode, plan, call_id


def check_tools(tools, read_only):
    # The read-only tools, in the order of tools. Every name must be unique, and read_only must name real tools.
    names = set()
    for tool in tools:
        name = (tool.get("function") or {}).get("name")
        if not isinstance(name, str) or not name:
            raise PlanModeError("plan_mode: every tool needs a function name")
        if name.lower() in ALIASES:
            raise PlanModeError('plan_mode: the name "%s" is kept for the plan tool' % name)
        if name in names:
            raise PlanModeError('plan_mode: two tools are named "%s"' % name)
        names.add(name)
    for name in read_only:
        if name not in names:
            raise PlanModeError('plan_mode: "%s" in read_only is not in tools' % name)
    allowed = set(read_only)
    return [tool for tool in tools if tool["function"]["name"] in allowed]


def answer_text(approve, plan, feedback):
    # The approved plan goes into the conversation, so the model works from the text the user saw.
    if approve:
        return APPROVED + plan + ("\n\nThe user's notes:\n" + feedback if feedback else "")
    return REJECTED + (FEEDBACK % feedback if feedback else NO_REASON)


def refused_text(name, usable):
    # The model's tool name is quoted back, so it is clipped.
    shown = name if len(name) <= 60 else name[:60] + "..."
    listed = ", ".join([tool["function"]["name"] for tool in usable] + [PRESENT_PLAN])
    return REFUSED % ('"' + shown + '"', listed)


def read_plan(arguments, max_plan_chars):
    # The plan text, or None and the reason it cannot be used. "" reads as {}, as some servers send it.
    try:
        args = json.loads(arguments) if isinstance(arguments, str) and arguments.strip(BLANK) else {}
    except ValueError:
        return "", BAD_PLAN
    if not isinstance(args, dict):
        return "", BAD_PLAN
    value = next((args[k] for k in PLAN_KEYS if k in args), None)
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        value = "\n".join(value)  # steps sent as a list of lines
    text = value.strip(BLANK) if isinstance(value, str) else ""
    if not text:
        return "", BAD_PLAN
    if len(text) > max_plan_chars:
        return "", LONG_PLAN % (len(text), max_plan_chars)
    return text, None


def present_plan_definition():
    # A fresh definition each call, so a caller can change its own copy safely.
    return {"type": "function", "function": {
        "name": PRESENT_PLAN,
        "description": DESCRIPTION,
        "parameters": {"type": "object", "properties": {
            "plan": {"type": "string", "description": "The whole plan in Markdown, as numbered steps."},
        }, "required": ["plan"]},
    }}
