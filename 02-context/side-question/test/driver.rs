// Test driver: reads a scenario input, calls side_question, returns the answer.

use serde_json::Value;

#[path = "../side_question.rs"]
mod side_question;

// the model: (messages, tools) -> reply
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

pub fn run(input: &Value, llm: Llm) -> Result<Value, String> {
    let messages = input["messages"].as_array().ok_or("input.messages must be a list")?;
    let question = input["question"].as_str().ok_or("input.question must be a string")?;
    let tools: &[Value] = input["tools"].as_array().map(|t| t.as_slice()).unwrap_or(&[]);
    let answer = side_question::side_question(messages, llm, question, tools)?;
    Ok(Value::String(answer))
}
