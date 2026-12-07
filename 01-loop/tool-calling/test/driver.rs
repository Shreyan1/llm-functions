// Test driver: builds fake tools from the input table, runs the tool calls, returns the results.
// With "request" in the input it first asks the model (live cases); otherwise the
// assistant message comes from the input.

use serde_json::{json, Map, Value};
use std::collections::HashMap;

#[path = "../tool_calling.rs"]
mod tool_calling;

use tool_calling::Handler;

// the model: (messages, tools) -> reply
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

// read_file: a table of files. add: a + b. echo: returns text.
// show_args: the arguments as JSON. fail: always errors with the given text.
fn make_handlers(table: &Map<String, Value>) -> HashMap<String, Handler> {
    let mut handlers: HashMap<String, Handler> = HashMap::new();
    for (name, setting) in table {
        let setting = setting.clone();
        let handler: Handler = match name.as_str() {
            "read_file" => Box::new(move |args: &Value| {
                let path = args["path"].as_str().unwrap_or("");
                match setting[path].as_str() {
                    Some(text) => Ok(text.to_string()),
                    None => Err(format!("no such file: {}", path)),
                }
            }),
            "add" => Box::new(|args: &Value| {
                let a = args["a"].as_i64().ok_or("a is not an integer")?;
                let b = args["b"].as_i64().ok_or("b is not an integer")?;
                Ok((a + b).to_string())
            }),
            "echo" => Box::new(|args: &Value| Ok(args["text"].as_str().unwrap_or("").to_string())),
            "show_args" => Box::new(|args: &Value| Ok(args.to_string())),
            "fail" => Box::new(move |_: &Value| Err(setting.as_str().unwrap_or("").to_string())),
            _ => continue,
        };
        handlers.insert(name.clone(), handler);
    }
    handlers
}

pub fn run(input: &Value, llm: Llm) -> Result<Value, String> {
    let tools = input["tools"].as_array().ok_or("input.tools must be a list")?;
    let table = input["handlers"].as_object().ok_or("input.handlers must be an object")?;
    let max_result_chars = input["max_result_chars"].as_u64().unwrap_or(8000) as usize;
    let mut result = Map::new();
    let mut message = input["message"].clone();
    if let Some(request) = input["request"].as_str() {
        message = llm(&[json!({"role": "user", "content": request})], tools)?["message"].clone();
        result.insert("reply".to_string(), message.clone());
    }
    let messages = tool_calling::run_tool_calls(&message, tools, &make_handlers(table), max_result_chars)?;
    result.insert("messages".to_string(), json!(messages));
    Ok(Value::Object(result))
}
