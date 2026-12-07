// probe: a quick health check for a new model and server.
//   let result = probe::probe(&llm);
//   println!("{}", result["summary"]);
// `llm(messages, tools)` is any model function (empty `tools` = no tools; see 00-start-here/client). Makes five small
// requests and returns {"checks": [{"name","ok","detail"}], "ok", "summary"}; a failed request becomes a failed check.
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};
// The model: (messages, tools) -> reply.
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;
type Verdict = (bool, String);

const TOOL: &str = "get_stock_count";
const PLAIN_QUESTION: &str = "What is the capital of France? Answer in one word.";
const TOOL_REQUEST: &str = "How many widgets are in stock? Use the get_stock_count tool with item set to widget.";
const TOOL_RESULT: &str = "Units in stock: 7243";
const NO_TOOL_QUESTION: &str = "What is the capital of Italy? Answer in one word.";
const LONG_QUESTION: &str = "Question: what is the vault code? Answer with the number only.";
const FILLER_BYTES: usize = 24000; // about 6,000 estimated tokens
const WORDS: [[&str; 8]; 4] = [ // subjects, verbs, objects, places: eight each, for filler that varies
    ["The harbour master", "A travelling surveyor", "The night baker", "Our new librarian",
     "The old ferryman", "A curious botanist", "The village clockmaker", "A retired pilot"],
    ["counted", "painted", "repaired", "measured", "carried", "sketched", "polished", "weighed"],
    ["twelve copper lanterns", "a stack of faded maps", "three crates of green apples", "the broken weather vane",
     "a ledger of tide tables", "seven wooden stools", "a bundle of dry reeds", "the long iron gate"],
    ["beside the quiet canal", "before the morning market", "under the stone bridge", "behind the grain store",
     "along the northern road", "inside the empty chapel", "across the salt marsh", "near the lighthouse stairs"],
];
// Said when an empty reply stopped at the output limit (a thinking model that used all of it on thinking).
const CUT_OFF: &str =
    "The reply was empty at the output limit, probably used up by thinking: raise the limit or turn thinking off.";
const SETTING: &str = "llama-server option -c, Ollama OLLAMA_CONTEXT_LENGTH, LM Studio's context length at model load";
// Failed warnings do not change `ok`: an agent can estimate token counts and survives a needless tool call.
const WARNINGS: [(&str, &str); 2] = [
    ("reports_usage", "no token counts, so context tracking will rely on estimates"),
    ("answers_without_tools_when_not_needed", "the model may call tools when none is needed"),
];

pub fn probe(llm: Llm) -> Value {
    let (checks, tools) = (&mut Vec::new(), make_tools());
    // 1. replies: a plain question gets a non-empty text answer.
    let reply1 = run(llm, checks, "replies", &[user(PLAIN_QUESTION)], &[], "", &|r| match text_of(r).as_str() {
        "" => empty(r, "The reply was empty, so check the model name and the server's chat template."),
        text => (true, format!("The model answered a plain question ({} characters).", text.chars().count())),
    });

    // 2. reports_usage: the reply carried token counts. Reads reply 1, so it makes no request.
    let tokens = |r: &Value| (r["usage"]["prompt_tokens"].as_u64(), r["usage"]["completion_tokens"].as_u64());
    let (ok, detail) = match reply1.as_ref().map(tokens) {
        None => (false, "skipped: the first request failed, so there is no reply to inspect.".to_string()),
        Some((Some(p), Some(c))) => (true, format!("The reply included token counts ({p} prompt, {c} completion).")),
        Some(_) => (false, "The reply had no token counts, so context tracking will rely on estimates.".to_string()),
    };
    add(checks, "reports_usage", ok, &detail);

    // 3. calls_a_tool: given one tool and a request that needs it, the reply calls that tool.
    let reply3 = run(llm, checks, "calls_a_tool", &[user(TOOL_REQUEST)], &tools, "", &judge_call);
    let call = reply3.as_ref().and_then(|r| calls_of(r).into_iter().find(|c| name_of(c) == TOOL));

    // 4. arguments_are_valid: the call's arguments are a JSON object with item = widget.
    // 5. uses_tool_result: answer with a value the model cannot guess; the final answer must contain it.
    if let (Some(call), Some(reply3)) = (call, reply3) {
        let (ok, detail) = check_arguments(call["function"]["arguments"].as_str().unwrap_or(""));
        add(checks, "arguments_are_valid", ok, &detail);
        // Send back only the call we answer, so no tool call is left without a result.
        let asked = json!({"role": "assistant", "content": reply3["message"]["content"].as_str().unwrap_or(""),
            "tool_calls": [call]});
        let result = json!({"role": "tool", "tool_call_id": call["id"].as_str().unwrap_or(""), "content": TOOL_RESULT});
        let (messages, hint) = ([user(TOOL_REQUEST), asked, result], " (the chat template may reject tool results)");
        run(llm, checks, "uses_tool_result", &messages, &tools, hint, &judge_result);
    } else {
        add(checks, "arguments_are_valid", false, "skipped: calls_a_tool failed, so there are no arguments to check.");
        add(checks, "uses_tool_result", false, "skipped: calls_a_tool failed, so there is no tool call to answer.");
    }

    // 6. answers_without_tools_when_not_needed: small models that call tools compulsively make poor agents.
    run(llm, checks, "answers_without_tools_when_not_needed", &[user(NO_TOOL_QUESTION)], &tools, "", &judge_no_tool);

    // 7. keeps_long_context: a fact at the very start of a long prompt must survive.
    let prompt = format!("Remember this fact: the vault code is 4821.\n\nHere is some unrelated background text.\n\n\
{}\n\n{}", make_filler(), LONG_QUESTION);
    let estimate = prompt.len().div_ceil(4);
    run(llm, checks, "keeps_long_context", &[user(&prompt)], &[], "", &|r| judge_context(r, estimate));

    // 8. Summarise: `ok` means none of the five required checks failed.
    summarise(checks)
}

fn run(llm: Llm, checks: &mut Vec<Value>, name: &str, messages: &[Value], tools: &[Value], hint: &str,
       judge: &dyn Fn(&Value) -> Verdict) -> Option<Value> {
    let reply = llm(messages, tools);
    let (ok, detail) = match &reply {
        Ok(r) => judge(r),
        Err(e) => (false, format!("The request failed: {}{}", e.chars().take(300).collect::<String>(), hint)),
    };
    add(checks, name, ok, &detail);
    reply.ok()
}

fn judge_call(r: &Value) -> Verdict {
    let calls = calls_of(r);
    match calls.first() {
        _ if calls.iter().any(|c| name_of(c) == TOOL) => (true, format!("The model called {}.", TOOL)),
        Some(first) => (false, format!("The model called {} instead of {}.", name_of(first), TOOL)),
        // Local servers differ: some leave an unparsed call in the text, some have no parser enabled.
        None => (false, "The model answered in text instead of calling the tool, so the server may not support tool \
calling or the model may not be trained for it.".into()),
    }
}

fn judge_result(r: &Value) -> Verdict {
    match (calls_of(r).is_empty(), has_number(&text_of(r), "7243")) {
        (false, _) => (false, "The model called a tool again instead of answering from the result.".into()),
        (true, true) => (true, "The final answer used the tool result, so the server accepts tool messages.".into()),
        (true, false) => (false, "The final answer did not contain 7243, so the model ignored the tool result.".into()),
    }
}

fn judge_no_tool(r: &Value) -> Verdict {
    match calls_of(r).first() {
        Some(first) => (false, format!("The model called {} for a question that needs no tool.", name_of(first))),
        None if text_of(r).is_empty() => empty(r, "The reply was empty."),
        None => (true, "The model answered in text without calling a tool.".into()),
    }
}

fn judge_context(r: &Value, estimate: usize) -> Verdict {
    if has_number(&text_of(r), "4821") {
        (true, format!("The model remembered a fact from the start of a prompt of about {} tokens.", estimate))
    } else if let Some(counted) = r["usage"]["prompt_tokens"].as_u64().filter(|n| n * 2 < estimate as u64) {
        (false, format!("The server counted only {} prompt tokens for a prompt of about {}, so it truncated \
the prompt; raise its context length ({}).", counted, estimate, SETTING))
    } else {
        (false, format!("The model lost a fact from the start of a prompt of about {} tokens; the most common \
cause is a server context length set too low ({}).", estimate, SETTING))
    }
}

fn summarise(checks: &[Value]) -> Value {
    let is_warning = |c: &Value| WARNINGS.iter().any(|(n, _)| c["name"] == *n);
    let failed: Vec<&Value> = checks.iter().filter(|c| c["ok"] == false && !is_warning(c)).collect();
    let warned: Vec<&Value> = checks.iter().filter(|c| c["ok"] == false && is_warning(c)).collect();
    let names = |v: &[&Value]| v.iter().map(|c| c["name"].as_str().unwrap_or("")).collect::<Vec<_>>().join(", ");
    let mut summary = "Usable for an agent: every required check passed.".to_string();
    if let Some(first) = failed.first() {
        summary = format!("Not usable for an agent yet: {} of the 5 required checks failed ({}). Fix this first: {}",
            failed.len(), names(&failed), first["detail"].as_str().unwrap_or(""));
        if !warned.is_empty() { summary += &format!(" Warnings: {}.", names(&warned)); }
    } else if !warned.is_empty() {
        let parts: Vec<_> = WARNINGS.iter().filter(|w| warned.iter().any(|c| c["name"] == w.0)).map(|w| w.1).collect();
        summary = format!("Usable for an agent, but: {}.", parts.join("; "));
    }
    json!({"checks": checks, "ok": failed.is_empty(), "summary": summary})
}

fn check_arguments(arguments: &str) -> Verdict {
    match serde_json::from_str::<Value>(arguments) {
        Err(_) => (false, "The arguments were not valid JSON.".into()),
        Ok(Value::Object(object)) => match object.get("item") {
            None => (false, "The arguments did not include the required parameter item.".into()),
            Some(Value::String(t)) if t.trim().to_lowercase() == "widget" =>
                (true, "The arguments were a JSON object with item set to widget.".into()),
            Some(_) => (false, "The item argument was not widget as asked.".into()),
        },
        Ok(_) => (false, "The arguments were JSON but not an object.".into()),
    }
}

fn make_tools() -> Vec<Value> {
    vec![json!({"type": "function", "function": {"name": TOOL,
        "description": "Return how many units of an item are in the warehouse.",
        "parameters": {"type": "object", "required": ["item"],
            "properties": {"item": {"type": "string", "description": "The item name, for example widget"}}}}})]
}

fn make_filler() -> String {
    // Varied, deterministic ASCII text; the small generator gives the same numbers in every language.
    let (mut state, mut n, mut text) = (1u64, 0, String::new());
    while text.len() < FILLER_BYTES {
        n += 1;
        let words: Vec<&str> = WORDS.iter().map(|choices| {
            state = (state * 75 + 74) % 65537;
            choices[(state % 8) as usize]
        }).collect();
        text += &format!("Entry {}: {}.{}", n, words.join(" "), if n % 8 == 0 { "\n\n" } else { " " });
    }
    text.trim().to_string()
}

// Digits only: a real model answered "7,243" to a result of 7243.
fn has_number(answer: &str, digits: &str) -> bool {
    answer.chars().filter(|c| c.is_ascii_digit()).collect::<String>().contains(digits)
}

fn add(out: &mut Vec<Value>, name: &str, ok: bool, d: &str) { out.push(json!({"name": name, "ok": ok, "detail": d})) }
fn empty(r: &Value, g: &str) -> Verdict { (false, if r["finish_reason"] == "length" { CUT_OFF } else { g }.into()) }
fn name_of(call: &Value) -> &str { call["function"]["name"].as_str().unwrap_or("") }
fn calls_of(reply: &Value) -> Vec<Value> { reply["message"]["tool_calls"].as_array().cloned().unwrap_or_default() }
fn text_of(reply: &Value) -> String { reply["message"]["content"].as_str().unwrap_or("").trim().to_string() }
fn user(content: &str) -> Value { json!({"role": "user", "content": content}) }
