// system_prompt - build an agent's system prompt from its parts, in a fixed order, within a token budget.
//
//   let env = json!({"cwd": "/src/app", "os": "linux", "date": "2026-12-07", "git": "On main, 2 files changed"});
//   let rules = [json!({"path": "AGENTS.md", "text": "Run the tests before you commit."})];
//   let out = build_system_prompt("You are a coding assistant.", &env, &tools, &rules, 4000)?;
//
// Returns {"prompt", "tokens", "trimmed"}. Order: role, tools, instruction files, environment, git status.
// Trimmed first: git status, tools, instruction files (first given first), environment. Never the role.
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};

const ENV_KEYS: [&str; 4] = ["cwd", "os", "date", "git"];
const ENV_LABELS: [(&str, &str); 3] = [("cwd", "Working folder"), ("os", "Operating system"), ("date", "Date")];
const MARKER: &str = "\n[... cut to fit the token budget]";
const SPACE: [char; 4] = [' ', '\t', '\r', '\n']; // spelled out, so all three languages strip the same characters

pub fn build_system_prompt(
    role: &str,
    env: &Value,
    tools: &[Value],
    instructions: &[Value],
    budget: usize,
) -> Result<Value, String> {
    if budget == 0 {
        return Err("system_prompt: budget must be a positive integer".to_string());
    }
    if role.trim_matches(SPACE).is_empty() {
        return Err("system_prompt: role must not be empty".to_string());
    }

    // 1. Render each section as (rank, heading, body) in prompt order. Rank is trim order.
    let mut sections = render_sections(env, tools, instructions)?;

    // 2. Measure in UTF-8 bytes: ceil(bytes / 4) <= budget exactly when bytes <= 4 * budget.
    let role = role.trim_matches(SPACE);
    let room = 4 * budget;
    if role.len() > room {
        return Err(format!(
            "system_prompt: the role alone is {} tokens, over the budget of {budget}",
            role.len().div_ceil(4)
        ));
    }
    let sizes: Vec<usize> = sections.iter().map(|(_, heading, body)| heading.len() + 2 + body.len()).collect();
    let mut total = role.len() + sizes.iter().sum::<usize>() + 2 * sections.len(); // each follows a blank line

    // 3. Trim lowest rank first; the part that crosses the limit keeps the whole lines that fit.
    let mut trimmed: Vec<Value> = Vec::new();
    let mut order: Vec<usize> = (0..sections.len()).collect();
    order.sort_by_key(|&i| sections[i].0);
    for i in order {
        if total <= room {
            break;
        }
        let heading = &sections[i].1;
        let space = room as i64 - (total - sizes[i]) as i64 - (heading.len() + 2 + MARKER.len()) as i64;
        let body = clip(&sections[i].2, space);
        let new_size = if body.is_empty() { 0 } else { heading.len() + 2 + body.len() + 2 };
        let action = if body.is_empty() { "dropped" } else { "clipped" };
        let removed = (sizes[i] + 2 - new_size).div_ceil(4);
        trimmed.push(json!({"part": &heading[2..], "action": action, "removed_tokens": removed}));
        total = total + new_size - sizes[i] - 2;
        sections[i].2 = body; // "" when dropped
    }

    // 4. Join what is left, in the fixed order.
    let mut parts = vec![role.to_string()];
    parts.extend(sections.iter().filter(|s| !s.2.is_empty()).map(|(_, heading, body)| format!("{heading}\n\n{body}")));
    let prompt = parts.join("\n\n");
    Ok(json!({"prompt": prompt, "tokens": prompt.len().div_ceil(4), "trimmed": trimmed}))
}

// a rendered section: (rank in trim order, heading, body)
type Section = (u8, String, String);

fn render_sections(env: &Value, tools: &[Value], instructions: &[Value]) -> Result<Vec<Section>, String> {
    // Checks the parts and renders the non-empty ones; the list order is the prompt order.
    for (key, value) in env.as_object().into_iter().flatten() {
        if !ENV_KEYS.contains(&key.as_str()) {
            return Err(format!("system_prompt: unknown environment fact: {key}"));
        }
        if !value.is_string() {
            return Err(format!("system_prompt: environment fact {key} must be a string"));
        }
    }
    let fact = |key: &str| env[key].as_str().unwrap_or("").trim_matches(SPACE);
    let mut sections: Vec<Section> = Vec::new();
    let mut lines: Vec<String> = Vec::new();
    for (i, tool) in tools.iter().enumerate() {
        let name = tool["function"]["name"].as_str().unwrap_or("");
        if name.is_empty() {
            return Err(format!("system_prompt: tools[{i}] has no name"));
        }
        let description = tool["function"]["description"].as_str().unwrap_or("").trim_matches(SPACE);
        let first = description.split('\n').next().unwrap_or("");
        lines.push(if first.is_empty() { format!("- {name}") } else { format!("- {name}: {first}") });
    }
    if !lines.is_empty() {
        sections.push((1, "# Tools".to_string(), lines.join("\n")));
    }
    for (i, item) in instructions.iter().enumerate() {
        let (path, text) = match (item["path"].as_str(), item["text"].as_str()) {
            (Some(path), Some(text)) if !path.is_empty() => (path, text),
            _ => return Err(format!("system_prompt: instructions[{i}] needs a path and a text")),
        };
        if !text.trim_matches(SPACE).is_empty() {
            // an empty file adds nothing
            sections.push((2, format!("# Instructions from {path}"), text.trim_matches(SPACE).to_string()));
        }
    }
    let facts: Vec<String> = ENV_LABELS
        .iter()
        .filter(|(key, _)| !fact(key).is_empty())
        .map(|(key, label)| format!("{label}: {}", fact(key)))
        .collect();
    if !facts.is_empty() {
        sections.push((3, "# Environment".to_string(), facts.join("\n")));
    }
    if !fact("git").is_empty() {
        sections.push((0, "# Git status".to_string(), fact("git").to_string())); // last, because it changes most often
    }
    Ok(sections)
}

fn clip(body: &str, space: i64) -> String {
    // The whole lines of body that fit in space bytes, plus MARKER; "" if not one fits.
    // Whole lines only, because half a rule can mean the opposite of the rule.
    let mut used: i64 = 0;
    let mut kept: Vec<&str> = Vec::new();
    for line in body.split('\n') {
        used += line.len() as i64 + 1; // each line after the first follows a newline
        if used > space + 1 {
            break;
        }
        kept.push(line);
    }
    let text = kept.join("\n");
    let text = text.trim_end_matches(SPACE);
    if text.trim_matches(SPACE).is_empty() {
        return String::new();
    }
    format!("{text}{MARKER}")
}
