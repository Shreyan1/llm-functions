// side_question - answer a quick question about a conversation without changing it.
//
//   let answer = side_question(&messages, &llm, "Which file did we change first?", &[])?;
//   let answer = side_question(&messages, &llm, "What was the port?", &agent_tools)?;
//
// messages: OpenAI-style chat messages (serde_json values), in any state. llm(messages, tools) -> {"message"}.
// Returns the answer string. Nothing is appended anywhere; `tools` (empty = none) is only passed through.
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};

// the model: (messages, tools) -> reply
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

const REQUEST: &str = "This is a side question about the conversation above. It is not part of the task.
Answer it briefly, using only what is in the conversation above.
Do not continue the task and do not call any tools.
If the conversation does not contain the answer, say so.

Question: ";
const PLACEHOLDER: &str = "(still running)"; // result text for a tool call that has not finished
const BRIDGE: &str = "(working on it)"; // stands in for the reply an unanswered user message is waiting for

pub fn side_question(
    messages: &[Value],
    llm: Llm,
    question: &str,
    tools: &[Value],
) -> Result<String, String> {
    // 1. An empty question is an error.
    if question.trim().is_empty() {
        return Err("side_question: the question is empty".to_string());
    }

    // 2. Copy the conversation.
    let mut request = messages.to_vec();
    let role = |m: &Value| m["role"].as_str().unwrap_or("").to_string();

    // 3. If the last assistant message is followed only by tool results, add a placeholder
    //    result for each call without one. Chat templates reject a call with no result.
    if let Some(last) = messages.iter().rposition(|m| role(m) == "assistant") {
        let tail = &messages[last + 1..];
        if tail.iter().all(|m| role(m) == "tool") {
            let done: Vec<&str> = tail.iter().map(|m| m["tool_call_id"].as_str().unwrap_or("")).collect();
            for call in messages[last]["tool_calls"].as_array().into_iter().flatten() {
                let id = call["id"].as_str().unwrap_or("");
                if !done.contains(&id) {
                    request.push(json!({"role": "tool", "tool_call_id": id, "content": PLACEHOLDER}));
                }
            }
        }
    }

    // 4. Never two user messages in a row: bridge after an unanswered user message.
    if request.last().map(role) == Some("user".to_string()) {
        request.push(json!({"role": "assistant", "content": BRIDGE}));
    }

    // 5. Add the question inside the instruction.
    request.push(json!({"role": "user", "content": format!("{}{}", REQUEST, question)}));

    // 6. Ask once. `tools` goes through unchanged; the instruction forbids using them.
    let message = llm(&request, tools)?["message"].clone();

    // 7. A tool call is never run. Text next to a call is still the answer; a call alone is an error.
    let answer = message["content"].as_str().unwrap_or("").trim();
    if !answer.is_empty() {
        return Ok(answer.to_string());
    }
    if let Some(call) = message["tool_calls"].as_array().and_then(|c| c.first()) {
        let name = call["function"]["name"].as_str().unwrap_or("");
        return Err(format!("side_question: the model called the tool {} instead of answering", name));
    }
    Err("side_question: the model returned an empty answer".to_string())
}
