// mcp - a minimal Model Context Protocol client over stdio, so an agent can use the tools of any MCP server.
//
//   let mut session = mcp_connect("files", &["npx", "-y", "@modelcontextprotocol/server-filesystem", "/p"], &[], 60,
//       MAX_LINE_BYTES)?;                                    // session.tools: mcp__files__read_file and so on
//   let text = mcp_call(&mut session, name, arguments, 10000)?;
//   mcp_close(&mut session);                                 // -> "exited", "terminated" or "killed"
//
// mcp_connect returns a Session; mcp_call returns text for the model, or Err with a text. No model calls.
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};
use std::collections::HashMap;
use std::io::{BufRead, BufReader, Read, Write};
use std::os::unix::process::CommandExt;
use std::process::{Child, ChildStderr, ChildStdin, ChildStdout, Command, Stdio};
use std::sync::mpsc::{self, Receiver, RecvTimeoutError, SyncSender};
use std::time::{Duration, Instant};

const PROTOCOL: &str = "2026-07-28"; // the current spec: no handshake, every request carries its version in _meta
const LEGACY: &str = "2025-11-25"; // the newest version that starts with an initialize handshake
const LEGACY_OK: [&str; 4] = ["2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"]; // the tools part is the same
const CLIENT: &str = "llm-functions-mcp";
const PROBE_SECONDS: u64 = 5; // an older server may never answer server/discover
const GRACE: Duration = Duration::from_secs(2); // to wait at each step of shutdown, and for stderr to close
pub const MAX_LINE_BYTES: usize = 1048576; // one message; a longer line is dropped
const MAX_PAGES: usize = 20; // of tools/list
const MAX_NAME: usize = 64; // the longest function name OpenAI-style APIs accept
const MAX_DESCRIPTION: usize = 2000; // characters of a tool description
const STDERR_BYTES: usize = 2000; // the end of the server's stderr, kept for error messages
const QUEUE_LINES: usize = 16; // lines read ahead; the server waits when the queue is full
const CHUNK: u64 = 65536;
const STOPPED: &str = "mcp: server {} has stopped, so its tools cannot be used.";

pub struct Session {
    pub name: String, pub version: String, pub tools: Vec<Value>, pub skipped: Vec<String>,
    names: HashMap<String, String>, child: Child, stdin: Option<ChildStdin>,
    lines: Receiver<Option<Vec<u8>>>, // None in place of a dropped line; closed at the end of the output
    stderr: Receiver<Vec<u8>>, next_id: u64, timeout: u64, modern: bool, stopped: bool,
}

pub fn mcp_connect(name: &str, command: &[&str], env: &[(&str, &str)], timeout: u64, max_line_bytes: usize)
    -> Result<Session, String> {
    // 1. Check the arguments.
    if name.trim().is_empty() { return Err("mcp: the server name is empty.".to_string()); }
    if command.is_empty() || command.iter().any(|c| c.is_empty()) {
        return Err("mcp: the command must be a list of strings, the program first.".to_string());
    }
    if timeout < 1 { return Err("mcp: timeout must be a whole number of seconds, at least 1.".to_string()); }
    if max_line_bytes < 1 { return Err("mcp: max_line_bytes must be at least 1.".to_string()); }

    // 2. Start the server in its own process group, never through a shell, and read both outputs in threads.
    // env adds to the inherited environment, since servers often need PATH and HOME as well as a key.
    let not_started = format!("mcp: could not start server {} with {}.", name, command[0]);
    let mut child = Command::new(command[0]).args(&command[1..]).envs(env.iter().copied()).stdin(Stdio::piped())
        .stdout(Stdio::piped()).stderr(Stdio::piped()).process_group(0).spawn().map_err(|_| not_started.clone())?;
    let (stdout, stderr) = (child.stdout.take().ok_or(&not_started)?, child.stderr.take().ok_or(&not_started)?);
    let (sender, lines) = mpsc::sync_channel(QUEUE_LINES);
    std::thread::spawn(move || read_lines(stdout, sender, max_line_bytes));
    let (done, tail) = mpsc::channel();
    std::thread::spawn(move || read_tail(stderr, done));
    let mut s = Session { name: name.to_string(), version: String::new(), tools: Vec::new(), skipped: Vec::new(),
        names: HashMap::new(), stdin: child.stdin.take(), child, lines, stderr: tail, next_id: 0,
        timeout, modern: true, stopped: false };
    match handshake(&mut s).and_then(|has_tools| if has_tools { list_tools(&mut s) } else { Ok(()) }) {
        Ok(()) => Ok(s),
        Err(error) => {
            mcp_close(&mut s);
            Err(error)
        }
    }
}

fn handshake(s: &mut Session) -> Result<bool, String> {
    // 3. Ask server/discover first. A current server answers it; an older one refuses it or stays silent.
    let reply = request(s, "server/discover", json!({}), s.timeout.min(PROBE_SECONDS))?.unwrap_or(json!({}));
    let mut result = if reply["result"].is_object() { reply["result"].clone() } else { json!({}) };
    if reply.get("result").is_some() || reply["error"]["code"] == -32022 { // a current server, maybe another version
        let known = result["supportedVersions"].as_array().is_some_and(|v| v.contains(&json!(PROTOCOL)));
        s.version = if known { PROTOCOL.to_string() } else { String::new() };
    } else {
        // 4. An older server: the initialize handshake, then the initialized notification.
        s.modern = false;
        result = call(s, "initialize", json!({"protocolVersion": LEGACY, "capabilities": {},
            "clientInfo": {"name": CLIENT, "version": "1.0.0"}}))?;
        let version = result["protocolVersion"].as_str().unwrap_or("");
        s.version = if LEGACY_OK.contains(&version) { version.to_string() } else { String::new() };
    }
    if s.version.is_empty() {
        return Err(format!("mcp: server {} speaks none of the protocol versions this client knows.", s.name));
    }
    if !s.modern { send(s, &json!({"jsonrpc": "2.0", "method": "notifications/initialized"})); }
    Ok(result["capabilities"].is_object() && result["capabilities"].get("tools").is_some())
}

fn list_tools(s: &mut Session) -> Result<(), String> {
    // 5. List the tools page by page, and turn each into an OpenAI tool with a prefixed, cleaned name.
    let prefix = format!("mcp__{}__", clean(&s.name));
    let mut cursor = Value::Null;
    for _ in 0..MAX_PAGES {
        let page = call(s, "tools/list", if cursor.is_string() { json!({"cursor": cursor}) } else { json!({}) })?;
        for tool in page["tools"].as_array().map(|t| t.as_slice()).unwrap_or(&[]) {
            let Some(original) = tool["name"].as_str().filter(|name| !name.is_empty()) else {
                s.skipped.push("a tool without a name".to_string());
                continue;
            };
            let name: String = (prefix.clone() + &clean(original)).chars().take(MAX_NAME).collect();
            if s.names.contains_key(&name) {
                s.skipped.push(format!("{}: its name is the same as another tool's once cleaned", original));
                continue;
            }
            let schema = &tool["inputSchema"];
            let usable = schema.is_object() && schema.get("type").map_or(true, |t| t == "object");
            let mut params = if usable { schema.clone() } else { json!({}) };
            params["type"] = json!("object"); // a template or grammar may expect an object schema
            if !params["properties"].is_object() {
                params["properties"] = json!({});
            }
            let text = tool["description"].as_str().unwrap_or("");
            let description: String = text.chars().take(MAX_DESCRIPTION).collect();
            s.names.insert(name.clone(), original.to_string());
            s.tools.push(json!({"type": "function",
                "function": {"name": name, "description": description, "parameters": params}}));
        }
        cursor = page["nextCursor"].clone();
        if !cursor.as_str().is_some_and(|c| !c.is_empty()) {
            return Ok(());
        }
    }
    Ok(())
}

pub fn mcp_call(session: &mut Session, name: &str, arguments: &str, max_chars: usize) -> Result<String, String> {
    // 1. Map the model's tool name back to the server's, and parse the arguments.
    let tool = session.names.get(name).cloned()
        .ok_or_else(|| format!("mcp: server {} has no tool called {}.", session.name, name))?;
    if max_chars < 1 {
        return Err("mcp: max_chars must be at least 1.".to_string());
    }
    let empty = arguments.trim().is_empty(); // small models send "" for no arguments
    let args: Value = if empty { json!({}) } else { serde_json::from_str(arguments).unwrap_or(Value::Null) };
    if !args.is_object() {
        return Err(format!("mcp: the arguments for {} must be a JSON object.", name));
    }

    // 2. Call the tool, then turn each content item into text.
    let result = call(session, "tools/call", json!({"name": tool, "arguments": args}))?;
    let mut parts: Vec<String> = result["content"].as_array().map(|c| c.iter().map(content_text).collect())
        .unwrap_or_default();
    if let Some(structured) = result.get("structuredContent").filter(|_| parts.is_empty()) {
        parts.push(structured.to_string());
    }
    let mut text = if parts.is_empty() { "(the tool returned no content)".to_string() } else { parts.join("\n") };

    // 3. Cap the text, and mark a tool error so the model can read it and try again.
    let count = text.chars().count();
    if count > max_chars {
        let kept: String = text.chars().take(max_chars).collect();
        text = format!("{}\n[... {} more characters not shown ...]", kept, count - max_chars);
    }
    Ok(if result["isError"] == true { format!("The tool reported an error:\n{}", text) } else { text })
}

fn content_text(item: &Value) -> String {
    // One content item as text. Only text reaches the model; other kinds are named, so it knows they exist.
    let kind = item["type"].as_str().unwrap_or("");
    let resource = &item["resource"];
    match (kind, item["text"].as_str(), resource["text"].as_str()) {
        ("text", Some(text), _) | ("resource", _, Some(text)) => text.to_string(),
        ("image" | "audio", _, _) => format!("[{} {} not shown]", kind, item["mimeType"].as_str().unwrap_or("")),
        ("resource_link", _, _) => format!("[link to resource {}]", item["uri"].as_str().unwrap_or("")),
        ("resource", _, _) => format!("[binary resource {} not shown]", resource["uri"].as_str().unwrap_or("")),
        _ => format!("[content of type {} not shown]", if kind.is_empty() { "unknown" } else { kind }),
    }
}

pub fn mcp_close(session: &mut Session) -> String {
    // 1. Close the server's input, then wait; then SIGTERM to the group, then SIGKILL, each with a grace period.
    drop(session.stdin.take());
    for (how, signal) in [("exited", ""), ("terminated", "-TERM"), ("killed", "-KILL")] {
        if !signal.is_empty() { // the group, so whatever the server started stops too; std signals one process
            let group = format!("-{}", session.child.id());
            let status = Command::new("kill").args([signal, "--", &group]).stderr(Stdio::null()).status();
            status.map(|_| ()).unwrap_or_default(); // if kill cannot run, the next step still comes
        }
        let deadline = Instant::now() + GRACE;
        while Instant::now() < deadline {
            if !matches!(session.child.try_wait(), Ok(None)) {
                return how.to_string();
            }
            std::thread::sleep(Duration::from_millis(10));
        }
    }
    session.child.wait().map(|_| "killed".to_string()).unwrap_or_else(|e| e.to_string())
}

fn call(s: &mut Session, method: &str, params: Value) -> Result<Value, String> {
    // A request that must succeed: no answer in time and a JSON-RPC error are both errors.
    let seconds = s.timeout;
    let Some(reply) = request(s, method, params, seconds)? else {
        let plural = if seconds == 1 { "" } else { "s" };
        return Err(format!("mcp: server {} did not answer {} within {} second{}.", s.name, method, seconds, plural));
    };
    if !reply["error"].is_null() {
        let message = reply["error"]["message"].as_str().unwrap_or("no reason given");
        return Err(format!("mcp: server {} refused {}: {}", s.name, method, message));
    }
    Ok(if reply["result"].is_object() { reply["result"].clone() } else { json!({}) })
}

fn request(s: &mut Session, method: &str, mut params: Value, seconds: u64) -> Result<Option<Value>, String> {
    // Send one request and read lines until its answer comes. Returns the reply, or None after seconds.
    if s.stopped {
        return Err(STOPPED.replace("{}", &s.name));
    }
    s.next_id += 1;
    let id = s.next_id;
    if s.modern {
        params["_meta"] = json!({"io.modelcontextprotocol/protocolVersion": PROTOCOL,
            "io.modelcontextprotocol/clientCapabilities": {},
            "io.modelcontextprotocol/clientInfo": {"name": CLIENT, "version": "1.0.0"}});
    }
    send(s, &json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params}));
    let deadline = Instant::now() + Duration::from_secs(seconds);
    while Instant::now() < deadline {
        let line = match s.lines.recv_timeout(deadline.saturating_duration_since(Instant::now())) {
            Ok(Some(line)) => line,
            Ok(None) => return Err(format!("mcp: server {} sent a message too long to read while answering {}, \
so it was dropped.", s.name, method)),
            Err(RecvTimeoutError::Timeout) => break,
            Err(RecvTimeoutError::Disconnected) => return Err(stopped(s, method)),
        };
        let msg = match serde_json::from_slice::<Value>(&line) {
            Ok(msg) if msg.is_object() => msg,
            _ => continue, // a line that is not JSON, such as a log line printed to stdout by mistake
        };
        if msg.get("method").is_some() && msg.get("id").is_some() { // a request from the server: answer ping only
            send(s, &if msg["method"] == "ping" { json!({"jsonrpc": "2.0", "id": msg["id"], "result": {}}) } else {
                json!({"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "Method not found"}})
            });
        } else if msg.get("method").is_none() && msg["id"].as_u64() == Some(id) {
            return Ok(Some(msg));
        }
    }
    send(s, &json!({"jsonrpc": "2.0", "method": "notifications/cancelled",
        "params": {"requestId": id, "reason": "timeout"}}));
    Ok(None)
}

fn stopped(s: &mut Session, method: &str) -> String {
    s.stopped = true;
    let bytes = s.stderr.recv_timeout(GRACE).unwrap_or_default(); // waits for stderr to close: its last words
    let tail = String::from_utf8_lossy(&bytes).trim_end_matches(['\r', '\n']).to_string();
    let shown = if tail.is_empty() { String::new() } else { format!("\nThe end of its stderr:\n{}", tail) };
    format!("mcp: server {} stopped before it answered {}.{}", s.name, method, shown)
}

fn send(s: &mut Session, message: &Value) {
    // A server that has gone is noticed by request, at the end of its output, so a failed write is let pass.
    if let Some(stdin) = s.stdin.as_mut() {
        stdin.write_all(format!("{}\n", message).as_bytes()).and_then(|_| stdin.flush()).unwrap_or_default();
    }
}

fn read_lines(stdout: ChildStdout, lines: SyncSender<Option<Vec<u8>>>, max_line_bytes: usize) {
    // Send each line; a line over max_line_bytes becomes None. Dropping the sender marks the end.
    let mut reader = BufReader::new(stdout);
    let mut size = 1;
    while size > 0 {
        let mut line = Vec::new();
        size = (&mut reader).take(max_line_bytes as u64 + 1).read_until(b'\n', &mut line).unwrap_or(0);
        let too_long = line.len() > max_line_bytes && line.last() != Some(&b'\n');
        let mut unread = usize::from(too_long); // skip the rest of the long line, up to its newline
        while unread > 0 {
            let mut rest = Vec::new();
            let read = (&mut reader).take(CHUNK).read_until(b'\n', &mut rest).unwrap_or(0);
            unread = if rest.last() == Some(&b'\n') { 0 } else { read };
        }
        if size > 0 && lines.send(if too_long { None } else { Some(line) }).is_err() {
            return; // the session has gone
        }
    }
}

fn read_tail(mut stderr: ChildStderr, done: mpsc::Sender<Vec<u8>>) {
    // Keep only the last STDERR_BYTES, so a chatty server can neither block on a full pipe nor fill memory.
    let (mut buffer, mut kept) = (vec![0u8; CHUNK as usize], Vec::new());
    let mut size = 1;
    while size > 0 {
        size = stderr.read(&mut buffer).unwrap_or(0);
        kept.extend_from_slice(&buffer[..size]);
        kept.drain(..kept.len().saturating_sub(STDERR_BYTES));
    }
    done.send(kept).unwrap_or_default(); // fails only if the session has gone
}

fn clean(text: &str) -> String {
    // Tool names may hold only ASCII letters, digits, _ and -; anything else becomes _.
    text.chars().map(|c| if c.is_ascii_alphanumeric() || c == '_' || c == '-' { c } else { '_' }).collect()
}
