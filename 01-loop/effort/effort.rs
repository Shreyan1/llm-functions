// effort - turn one effort level (off, fast, low, medium, high) into the request fields for your server.
//
//   let settings = effort("low", "llama.cpp", 2048, 1024, "optional")?;
//   // merge settings["fields"] into the request body, then send it
//   check_reply(&reply)?;                 // Err if the thinking left no answer
//
// server: openai, llama.cpp, vllm, ollama or lmstudio. Returns {"fields", "thinking", "thinking_budget", "clamped"}.
// Independent reference code. Not the source of any product.

use serde_json::{json, Map, Value};

const LEVELS: [&str; 5] = ["off", "fast", "low", "medium", "high"];
const SERVERS: [&str; 5] = ["openai", "llama.cpp", "vllm", "ollama", "lmstudio"];
const MODES: [&str; 3] = ["none", "optional", "always"];
const NO_ANSWER: &str = "check_reply: the reply reached the output limit before any answer was written. The model \
probably spent it all on thinking: use a lower level, \"off\" or \"fast\", or raise max_output";
const CUT_SHORT: &str = "check_reply: the answer was cut off at the output limit after the thinking. Raise max_output";
const STOPPED: &str =
    "check_reply: the model stopped after its thinking without writing an answer. Try again with \"off\"";

// The thinking budget each level asks for, in tokens, before clamping.
fn level_budget(named: &str) -> u64 {
    match named {
        "medium" => 4096,
        "high" => 16384,
        _ => 1024,
    }
}

pub fn effort(level: &str, server: &str, max_output: u64, answer_tokens: u64, thinking_mode: &str)
    -> Result<Value, String> {
    // 1. Check every argument, so a typo never becomes a silent default.
    if !LEVELS.contains(&level) {
        return Err(format!("effort: unknown level \"{level}\"; use off, fast, low, medium or high"));
    }
    if !SERVERS.contains(&server) {
        return Err(format!("effort: unknown server \"{server}\"; use openai, llama.cpp, vllm, ollama or lmstudio"));
    }
    if !MODES.contains(&thinking_mode) {
        return Err(format!("effort: unknown thinking_mode \"{thinking_mode}\"; use none, optional or always"));
    }
    if max_output < 1 {
        return Err("effort: max_output must be a whole number, 1 or more".to_string());
    }
    if answer_tokens < 1 {
        return Err("effort: answer_tokens must be a whole number, 1 or more".to_string());
    }
    if answer_tokens > max_output {
        return Err(format!(
            "effort: answer_tokens ({answer_tokens}) is more than max_output ({max_output}), so the answer cannot fit"
        ));
    }

    // 2. Decide whether the model thinks, and at which level.
    if level == "off" && thinking_mode == "always" {
        return Err("effort: this model always thinks, so \"off\" cannot be honoured; use \"fast\"".to_string());
    }
    let thinking = thinking_mode == "always" || (thinking_mode == "optional" && level != "off" && level != "fast");
    let named = if level == "off" || level == "fast" { "low" } else { level }; // fast on a model that must think

    // 3. Size the thinking budget from the room left after the answer.
    let (mut budget, mut clamped) = (0, false);
    if thinking {
        let room = max_output - answer_tokens;
        if room < 1 {
            return Err(format!(
                "effort: no room to think, because max_output ({max_output}) leaves nothing after answer_tokens \
({answer_tokens}). Raise max_output, or use \"off\" or \"fast\""
            ));
        }
        budget = level_budget(named).min(room);
        clamped = room < level_budget(named);
    }

    // 4. Write the fields this server reads. A model with no thinking mode gets only the output limit.
    let mut fields = if thinking_mode == "none" { Map::new() } else { server_fields(server, thinking, named, budget) };
    let limit = if server == "openai" { "max_completion_tokens" } else { "max_tokens" };
    fields.insert(limit.to_string(), json!(max_output));
    Ok(json!({"fields": fields, "thinking": thinking, "thinking_budget": budget, "clamped": clamped}))
}

fn server_fields(server: &str, thinking: bool, named: &str, budget: u64) -> Map<String, Value> {
    // The thinking switches each server documents; see README for which are tested.
    let mut fields = Map::new();
    if server == "openai" || server == "ollama" || server == "lmstudio" {
        fields.insert("reasoning_effort".to_string(), json!(if thinking { named } else { "none" }));
        return fields;
    }
    fields.insert("chat_template_kwargs".to_string(), json!({"enable_thinking": thinking}));
    if thinking {
        fields.insert("reasoning_effort".to_string(), json!(named));
    }
    if server == "llama.cpp" {
        // 0 when off: the template switch and the budget together, as tested here
        fields.insert("reasoning_budget_tokens".to_string(), json!(budget));
    } else if thinking {
        fields.insert("thinking_token_budget".to_string(), json!(budget));
    }
    fields
}

pub fn check_reply(reply: &Value) -> Result<(), String> {
    // 5. Catch the reply a thinking model leaves when it runs out of room. Err; returns nothing.
    let message = &reply["message"];
    let text = message["content"].as_str().unwrap_or("").trim();
    let unclosed = text.starts_with("<think>") && !text.contains("</think>"); // cut off mid-thought, tags in the text
    let calls = message["tool_calls"].as_array().is_some_and(|c| !c.is_empty());
    let answered = (!text.is_empty() && !unclosed) || calls;
    let reasoning = unclosed || !reply["reasoning"].as_str().unwrap_or("").trim().is_empty();
    if reply["finish_reason"].as_str() == Some("length") {
        if !answered {
            return Err(NO_ANSWER.to_string()); // thinking used the whole output; servers that hide it look the same
        }
        if reasoning {
            return Err(CUT_SHORT.to_string());
        }
    }
    if !answered && reasoning {
        return Err(STOPPED.to_string());
    }
    Ok(())
}
