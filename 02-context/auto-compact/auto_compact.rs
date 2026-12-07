// auto_compact - before each model call, compact the conversation if it no longer fits.
//
//   let summarise = |m: &[Value], k| compact::compact(m, &llm, "", k, 2000);   // from 02-context/compact
//   let out = auto_compact(&messages, &summarise, 16000, 2048, None, Some(&reply["usage"]), sent)?;
//   let messages = out["messages"].clone();             // unchanged when out["compacted"] is false
//
// usage_messages: how many messages the request that produced `usage` held.
// Returns {"messages", "compacted", "tokens_before", "tokens_after"}; the input is not changed.
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};

// the summariser: (messages, keep_last) -> new messages
pub type Compact<'a> = &'a dyn Fn(&[Value], usize) -> Result<Vec<Value>, String>;

const OVERHEAD: usize = 4; // tokens a chat template adds around each message (role markers)
const CONTINUE: &str = "Continue the task from where you left off.";

fn estimate(m: &Value) -> usize {
    // ceil(UTF-8 bytes / 4) of everything the model reads, plus the overhead.
    let mut size = m["content"].as_str().unwrap_or("").len();
    for call in m["tool_calls"].as_array().map(|c| c.as_slice()).unwrap_or(&[]) {
        size += call["function"]["name"].as_str().unwrap_or("").len();
        size += call["function"]["arguments"].as_str().unwrap_or("").len();
    }
    OVERHEAD + size.div_ceil(4)
}

pub fn auto_compact(
    messages: &[Value],
    compact: Compact,
    context_window: usize,
    reserve_output: usize,
    trigger_tokens: Option<usize>,
    usage: Option<&Value>,
    usage_messages: usize,
) -> Result<Value, String> {
    // 1. Trigger: the prompt size above which we compact, 90% of the room by default.
    if reserve_output >= context_window {
        return Err("auto_compact: reserve_output must be smaller than context_window".to_string());
    }
    let room = context_window - reserve_output;
    let trigger = trigger_tokens.unwrap_or(room * 9 / 10).min(room);

    // 2. Measure. Trust the server's count for the messages it saw, estimate the rest.
    //    `hidden` is what the estimate missed (tool definitions, template, tokenizer).
    let sizes: Vec<usize> = messages.iter().map(estimate).collect();
    let mut before: usize = sizes.iter().sum();
    let mut hidden = 0;
    let reported = usage.and_then(|u| u["prompt_tokens"].as_u64());
    // More counted messages than we have means the count is stale (compacted since).
    if let Some(reported) = reported.filter(|_| usage_messages > 0 && usage_messages <= messages.len()) {
        let reported = reported as usize;
        hidden = reported.saturating_sub(sizes[..usage_messages].iter().sum());
        before = reported + sizes[usage_messages..].iter().sum::<usize>();
    }
    if before <= trigger {
        return Ok(json!({"messages": messages, "compacted": false, "tokens_before": before, "tokens_after": before}));
    }

    // 3. Tail kept word for word: from the last user message on, at most a quarter of the trigger.
    let n = messages.len();
    let mut start = 0;
    while start < n && messages[start]["role"] == "system" {
        start += 1;
    }
    let last_user = (start..n).rev().find(|&i| messages[i]["role"] == "user").unwrap_or(n);
    let (mut cut, mut tail) = (n, 0);
    while cut > last_user && tail + sizes[cut - 1] <= trigger / 4 {
        cut -= 1;
        tail += sizes[cut];
    }
    while cut < n && messages[cut]["role"] == "tool" {
        cut += 1; // a kept tool result needs its call
    }
    let keep_last = if cut <= start { 0 } else { n - cut }; // keeping everything leaves nothing to summarise

    // 4. Compact and measure again; once more keeping nothing; then stop instead of thrashing.
    let mut after = before;
    for keep in if keep_last > 0 { vec![keep_last, 0] } else { vec![0] } {
        let mut result = compact(messages, keep)?;
        // Ending on an assistant message when the model was due to speak makes small models stop.
        let last = messages.last().map(|m| m["role"].as_str().unwrap_or("")).unwrap_or("");
        if (last == "user" || last == "tool") && result.last().map(|m| m["role"] == "assistant") == Some(true) {
            result.push(json!({"role": "user", "content": CONTINUE}));
        }
        after = result.iter().map(estimate).sum::<usize>() + hidden;
        if after <= trigger {
            return Ok(json!({"messages": result, "compacted": true, "tokens_before": before, "tokens_after": after}));
        }
    }
    Err(format!(
        "auto_compact: still {} tokens after compacting, over the limit of {}; not compacting again",
        after, trigger
    ))
}
