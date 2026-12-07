// token_count: estimate how full the context window is, without a tokenizer.
//   let used = count_tokens(&messages, &tools, None)?;                  // integer estimate
//   let report = context_report(&messages, &tools, 16000, None, None)?; // breakdown by kind
//   let ratio = calibrate(used, prompt_tokens)?;              // per-mille, clamped to 500..2000
//   let used = count_tokens(&messages, &tools, Some(ratio))?;           // corrected estimate
// Text costs ceil(utf8_bytes / 4); each message adds 4. An empty tools slice means none.
// usage_messages: how many messages the request that produced `usage` held (0 = not given).
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};

pub fn count_tokens(messages: &[Value], tools: &[Value], calibration: Option<i64>) -> Result<i64, String> {
    check_calibration(calibration)?;
    // 1. Tool definitions, then 2. every message, each part scaled on its own
    let mut total = scale(tools_tokens(tools), calibration);
    for message in messages {
        let (own, calls) = message_tokens(message);
        total += scale(own + calls, calibration);
    }
    Ok(total)
}

pub fn context_report(
    messages: &[Value],
    tools: &[Value],
    context_window: i64,
    usage: Option<&Value>,
    calibration: Option<i64>,
    usage_messages: usize,
) -> Result<Value, String> {
    if context_window <= 0 {
        return Err("token_count: context_window must be a positive integer".to_string());
    }
    check_calibration(calibration)?;
    let mut calibration = calibration;

    // 1. Raw estimate of every part, counted once
    let tools_raw = tools_tokens(tools);
    let raw: Vec<(i64, i64)> = messages.iter().map(message_tokens).collect();

    // 2. A server-reported prompt size beats any estimate and any calibration argument.
    //    It covers the first n messages; a larger count is stale and ignored.
    let n = if usage_messages == 0 { messages.len() } else { usage_messages };
    let reported = usage.and_then(|u| u["prompt_tokens"].as_i64()).filter(|&t| t > 0 && n <= messages.len());
    if let Some(tokens) = reported {
        let seen = tools_raw + raw[..n].iter().map(|(own, calls)| own + calls).sum::<i64>();
        calibration = if seen > 0 { Some(calibrate(seen, tokens)?) } else { None };
    }

    // 3. Add each message to its kind; tool calls move out of the assistant message
    let (mut system, mut user, mut assistant, mut tool_calls, mut tool_results) = (0, 0, 0, 0, 0);
    let tools_size = scale(tools_raw, calibration);
    let mut sizes: Vec<(usize, &str, i64)> = Vec::new();
    for (index, (message, (own, calls))) in messages.iter().zip(&raw).enumerate() {
        let size = scale(own + calls, calibration);
        let calls_size = scale(*calls, calibration);
        let role = message["role"].as_str().unwrap_or("");
        match role {
            "system" => system += size - calls_size,
            "assistant" => assistant += size - calls_size,
            "tool" => tool_results += size - calls_size,
            _ => user += size - calls_size, // any other role counts as user
        }
        tool_calls += calls_size;
        sizes.push((index, role, size));
    }

    // 4. Totals: reported plus the estimate of later messages. Free never goes below 0.
    let total = match reported {
        Some(tokens) => tokens + raw[n..].iter().map(|(own, calls)| scale(own + calls, calibration)).sum::<i64>(),
        None => system + tools_size + user + assistant + tool_calls + tool_results,
    };
    let free = (context_window - total).max(0);
    let percent = total * 100 / context_window;

    // 5. Three largest messages, biggest first, ties by lower index
    sizes.sort_by(|a, b| b.2.cmp(&a.2).then(a.0.cmp(&b.0)));
    let largest: Vec<Value> = sizes
        .iter()
        .take(3)
        .map(|(index, role, tokens)| json!({"index": index, "role": role, "tokens": tokens}))
        .collect();

    Ok(json!({
        "system": system, "tools": tools_size, "user": user, "assistant": assistant,
        "tool_calls": tool_calls, "tool_results": tool_results,
        "total": total, "free": free, "percent": percent, "largest": largest,
        "source": if reported.is_some() { "reported" } else { "estimated" },
    }))
}

pub fn calibrate(estimated: i64, reported: i64) -> Result<i64, String> {
    if estimated <= 0 || reported <= 0 {
        return Err("token_count: calibrate needs two positive integers".to_string());
    }
    // reported / estimated in per-mille, rounded half up, clamped to 0.5x..2x
    Ok(((reported * 1000 + estimated / 2) / estimated).clamp(500, 2000))
}

fn check_calibration(calibration: Option<i64>) -> Result<(), String> {
    match calibration {
        Some(c) if c <= 0 => Err("token_count: calibration must be a positive integer (per-mille)".to_string()),
        _ => Ok(()),
    }
}

fn scale(tokens: i64, calibration: Option<i64>) -> i64 {
    calibration.map_or(tokens, |c| (tokens * c + 500) / 1000)
}

fn text_tokens(value: &Value) -> i64 {
    value.as_str().map_or(0, |s| s.len().div_ceil(4) as i64)
}

fn message_tokens(message: &Value) -> (i64, i64) {
    // (own, calls): the message itself (4 for role and template markers), and its tool calls
    let own = 4 + text_tokens(&message["content"]) + text_tokens(&message["tool_call_id"]);
    let mut calls = 0;
    for call in message["tool_calls"].as_array().map_or(&[][..], |c| c.as_slice()) {
        let function = &call["function"];
        calls += text_tokens(&call["id"]) + text_tokens(&function["name"]) + text_tokens(&function["arguments"]);
    }
    (own, calls)
}

fn tools_tokens(tools: &[Value]) -> i64 {
    // each definition as compact JSON, counted on its own
    let text = |tool: &Value| serde_json::to_string(tool).map_or(0, |s| s.len().div_ceil(4) as i64);
    tools.iter().map(text).sum()
}
