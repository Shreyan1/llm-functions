// Test driver: feeds read_stream a scripted list of chunks (or, with "request", a real streamed reply).
// Returns the reply, every piece shown live, how many reads were made and whether the stream was closed.

use serde_json::{json, Value};
// rule: allow R9 because the stream is moved into read_stream, so the driver shares its counters
use std::cell::Cell;
use std::io::Read;
use std::rc::Rc;

#[path = "../streaming_and_interrupt.rs"]
mod streaming_and_interrupt;

// the model: (messages, tools) -> reply; not used, the stream is scripted or requested here
pub type Llm<'a> = &'a dyn Fn(&[Value], &[Value]) -> Result<Value, String>;

// Scripted chunks, one per read, or a real response; counts reads and notes when it is dropped (closed).
struct Stream {
    chunks: Vec<Vec<u8>>,
    live: Option<Box<dyn Read>>,
    fail_after: usize,
    // rule: allow R9 because the stream is moved into read_stream, so its counters are shared
    reads: Rc<Cell<usize>>,
    // rule: allow R9 because the stream is moved into read_stream, so its counters are shared
    closed: Rc<Cell<bool>>,
}

impl Read for Stream {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        self.reads.set(self.reads.get() + 1);
        if let Some(live) = self.live.as_mut() {
            return live.read(buf);
        }
        if self.reads.get() > self.fail_after {
            return Err(std::io::Error::other("fake_stream: the connection was reset"));
        }
        let Some(chunk) = self.chunks.get(self.reads.get() - 1) else { return Ok(0) };
        let n = chunk.len().min(buf.len());
        buf[..n].copy_from_slice(&chunk[..n]);
        Ok(n)
    }
}

impl Drop for Stream {
    fn drop(&mut self) {
        self.closed.set(true);
    }
}

// The chunks as bytes; with chunk_size, the same bytes cut every chunk_size bytes, even inside a character.
fn scripted_chunks(input: &Value) -> Vec<Vec<u8>> {
    let chunks = input["chunks"].as_array().cloned().unwrap_or_default();
    let data: Vec<Vec<u8>> = chunks.iter().map(|c| c.as_str().unwrap_or("").as_bytes().to_vec()).collect();
    match input["chunk_size"].as_u64() {
        Some(size) if size > 0 => data.concat().chunks(size as usize).map(|c| c.to_vec()).collect(),
        _ => data,
    }
}

// Live cases: a real request with "stream": true.
fn open_live(input: &Value) -> Result<Box<dyn Read>, String> {
    let var = |name: &str, default: &str| std::env::var(name).unwrap_or_else(|_| default.to_string());
    let url = format!("{}/chat/completions", var("LLM_BASE_URL", "http://localhost:8080/v1").trim_end_matches('/'));
    let model = var("LLM_MODEL", "local");
    let body = json!({"model": model, "messages": input["request"], "temperature": 0, "stream": true});
    let mut request = ureq::post(&url).set("Content-Type", "application/json");
    let key = var("LLM_API_KEY", "");
    if !key.is_empty() {
        request = request.set("Authorization", &format!("Bearer {key}"));
    }
    let response = request.send_string(&body.to_string()).map_err(|e| format!("driver: {e}"))?;
    Ok(Box::new(response.into_reader()))
}

pub fn run(input: &Value, _llm: Llm) -> Result<Value, String> {
    let live = !input["request"].is_null();
    // rule: allow R9 because the stream is moved into read_stream, so its counters are shared
    let (reads, closed) = (Rc::new(Cell::new(0)), Rc::new(Cell::new(false)));
    let stream = Stream {
        chunks: scripted_chunks(input),
        live: if live { Some(open_live(input)?) } else { None },
        fail_after: input["fail_after"].as_u64().unwrap_or(1_000_000) as usize,
        reads: reads.clone(),
        closed: closed.clone(),
    };
    let stop_after = input["stop_after"].as_u64().unwrap_or(1_000_000) as usize;
    let mut pieces: Vec<Value> = Vec::new();
    let reply = streaming_and_interrupt::read_stream(
        stream,
        &mut |kind: &str, text: &str| pieces.push(json!([kind, text])),
        &|| reads.get() >= stop_after,
        input["max_bytes"].as_u64().unwrap_or(10_000_000) as usize,
        input["max_chunks"].as_u64().unwrap_or(100_000) as usize,
    )?;
    if live {
        // a real reply is long: report whether the live pieces add up to the content
        let shown: String = pieces.iter().filter(|p| p[0] == "content").filter_map(|p| p[1].as_str()).collect();
        let matches = shown == reply["message"]["content"].as_str().unwrap_or("");
        return Ok(json!({"reply": reply, "shown_matches": matches, "closed": closed.get()}));
    }
    Ok(json!({"reply": reply, "pieces": pieces, "reads": reads.get(), "closed": closed.get()}))
}
