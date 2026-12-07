// shell - run one shell command for the model, with a timeout and capped output: a tool definition and its handler.
//
//   let reply = llm(&messages, &[shell_tool()])?;                    // the definition the model reads
//   shell("pytest -q", "/my/project", 120, 10000, "bash")?;          // -> "Exit code 1.\nOutput:\n..."
//   shell("npm run dev", "/my/project", 5, 10000, "bash")?;          // -> "Timed out after 5 seconds, ..."
//
// Returns a short text for the model: how the command ended, then its output, or Err with a text. No model calls.
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};
use std::io::{ErrorKind, Read};
use std::os::unix::process::{CommandExt, ExitStatusExt};
use std::path::Path;
use std::process::{ChildStdout, Command, Stdio};
use std::sync::{mpsc, Arc, Mutex};
use std::time::{Duration, Instant};

pub fn shell_tool() -> Value {
    json!({
        "type": "function",
        "function": {
            "name": "shell",
            "description": "Run a shell command in the project directory and get back its exit code and its output, \
with stdout and stderr together. Each call starts a new shell, so cd and variables do not \
carry over to the next call. The command gets no input, so anything that waits for typing \
ends at once. It is stopped at the timeout, together with every process it started, and \
anything it leaves running in the background is stopped when it ends, so do not start \
servers or watch modes. Long output is cut in the middle.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "The command to run, as you would type it."},
                    "timeout": {"type": "integer",
                                "description": "Seconds to wait before stopping it, at most 600. Leave out for 120."}
                },
                "required": ["command"]
            }
        }
    })
}

pub const DEFAULT_TIMEOUT: u64 = 120; // seconds, when the model asks for none
const MAX_TIMEOUT: u64 = 600; // seconds; a longer request is cut to this, since small models often send milliseconds
pub const DEFAULT_MAX_BYTES: usize = 10000; // about 2,500 tokens of output, a sixth of a 16,000-token window
const GRACE: Duration = Duration::from_secs(1); // how long to wait for the pipe to close once the shell has ended
const POLL: Duration = Duration::from_millis(10); // how often to ask whether the shell has ended
const CHUNK: usize = 65536;
// /bin/sh points stderr at stdout, then becomes the chosen shell, so both reach one pipe in the order written.
const MERGE: &str = "exec \"$0\" -c \"$1\" 2>&1";
const SIGNALS: &[(i32, &str)] = &[(1, "SIGHUP"), (2, "SIGINT"), (3, "SIGQUIT"), (6, "SIGABRT"), (9, "SIGKILL"),
    (11, "SIGSEGV"), (13, "SIGPIPE"), (14, "SIGALRM"), (15, "SIGTERM")]; // same numbers on Linux and macOS
const TIMED_OUT: &str = "Timed out after {}, so the command and every process it started were stopped. If it needs \
more time, run it again with a larger timeout. Servers and watch modes never end, so do not run them here.";
const LEFT_RUNNING: &str = " Processes it left running in the background were stopped.";
const CUT: &str = "\n[... {} bytes not shown. To see them, send the output to a file and search it ...]\n";
const NOT_STARTED: &str = "shell: could not start /bin/sh.";

struct Kept {
    head: Vec<u8>,
    tail: Vec<u8>,
    total: usize,
}

pub fn shell(command: &str, cwd: &str, timeout: u64, max_bytes: usize, shell_path: &str) -> Result<String, String> {
    // 1. Check the arguments. The model chose command and timeout, so the errors are written for it.
    if command.trim().is_empty() {
        return Err("shell: the command is empty.".to_string());
    }
    if timeout < 1 {
        return Err("shell: timeout must be a whole number of seconds, at least 1.".to_string());
    }
    if max_bytes < 1 {
        return Err("shell: max_bytes must be at least 1.".to_string());
    }
    if !Path::new(cwd).is_dir() {
        return Err(format!("shell: the working directory {} does not exist.", cwd));
    }
    let seconds = timeout.min(MAX_TIMEOUT);

    // 2. Start the shell in a new process group, with empty input and stderr merged into stdout.
    let mut child = Command::new("/bin/sh").args(["-c", MERGE, shell_path, command]).current_dir(cwd)
        .stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::null()).process_group(0)
        .spawn().map_err(|_| NOT_STARTED.to_string())?;
    let mut pipe = child.stdout.take().ok_or(NOT_STARTED)?;
    let kept = Arc::new(Mutex::new(Kept { head: Vec::new(), tail: Vec::new(), total: 0 }));
    let shared = Arc::clone(&kept);
    let (done, finished) = mpsc::channel::<()>();
    std::thread::spawn(move || {
        let result = read_all(&mut pipe, &shared, max_bytes);
        drop(done); // tells the main thread that the pipe has closed
        result
    });

    // 3. Wait until the timeout. Then stop the whole group, not only the shell.
    let deadline = Instant::now() + Duration::from_secs(seconds);
    let mut status = None;
    while status.is_none() && Instant::now() < deadline {
        status = child.try_wait().map_err(|e| format!("shell: {}", e))?;
        if status.is_none() {
            std::thread::sleep(POLL);
        }
    }
    let mut timed_out = false;
    let status = match status {
        Some(status) => status,
        None => {
            timed_out = kill_group(child.id());
            child.wait().map_err(|e| format!("shell: {}", e))?
        }
    };

    // 4. Stop whatever the command left running in its group, such as `server &`.
    let left_running = !timed_out && kill_group(child.id());

    // 5. Wait briefly for the pipe to close. A process that left the group may hold it open.
    finished.recv_timeout(GRACE).unwrap_or_default();

    // 6. Say how it ended, then the output with its middle cut out if it was too long.
    let status_text = ending(timed_out, seconds, status.signal(), status.code().unwrap_or(0));
    let result = status_text + if left_running { LEFT_RUNNING } else { "" };
    let kept = kept.lock().map_err(|_| "shell: the output could not be read.".to_string())?;
    let mut text = String::from_utf8_lossy(&kept.head).to_string();
    let omitted = kept.total - kept.head.len() - kept.tail.len();
    if omitted > 0 {
        text.push_str(&CUT.replace("{}", &omitted.to_string()));
    }
    text.push_str(&String::from_utf8_lossy(&kept.tail));
    let text = text.trim_end_matches(['\r', '\n']);
    Ok(result + &if text.is_empty() { "\nNo output.".to_string() } else { format!("\nOutput:\n{}", text) })
}

fn read_all(pipe: &mut ChildStdout, kept: &Mutex<Kept>, max_bytes: usize) -> Result<(), String> {
    // Keep the first half of max_bytes and a rolling window of the last half, so memory stays bounded.
    let head_cap = max_bytes / 2;
    let tail_cap = max_bytes - head_cap;
    let mut buffer = vec![0u8; CHUNK];
    let mut size = 1;
    while size > 0 {
        // ends at end of file, which comes at the latest when the group is stopped
        size = match pipe.read(&mut buffer) {
            Ok(n) => n,
            Err(e) if e.kind() == ErrorKind::Interrupted => continue, // a signal arrived: read again
            Err(e) => return Err(e.to_string()),
        };
        let chunk = &buffer[..size];
        let mut kept = kept.lock().map_err(|_| "shell: the output could not be kept.".to_string())?;
        let split = (head_cap - kept.head.len()).min(chunk.len());
        kept.head.extend_from_slice(&chunk[..split]);
        kept.tail.extend_from_slice(&chunk[split..]);
        let extra = kept.tail.len().saturating_sub(tail_cap);
        kept.tail.drain(..extra);
        kept.total += chunk.len();
    }
    Ok(())
}

fn kill_group(pid: u32) -> bool {
    // True if any process was still in the group. The system's kill, since std can only signal one process.
    let target = format!("-{}", pid); // a negative id names the group (process_group(0) made it the shell's pid)
    let status = Command::new("kill").args(["-KILL", "--", &target]).stdout(Stdio::null()).stderr(Stdio::null())
        .status();
    status.map(|s| s.success()).unwrap_or(false)
}

fn signal_text(number: i32) -> String {
    match SIGNALS.iter().find(|(n, _)| *n == number) {
        Some((_, name)) => format!("signal {} ({})", number, name),
        None => format!("signal {}", number),
    }
}

fn ending(timed_out: bool, seconds: u64, signal_number: Option<i32>, code: i32) -> String {
    if timed_out {
        let time = if seconds == 1 { "1 second".to_string() } else { format!("{} seconds", seconds) };
        return TIMED_OUT.replace("{}", &time);
    }
    if let Some(number) = signal_number {
        return format!("Killed by {}.", signal_text(number));
    }
    match code {
        126 => "Exit code 126, which usually means a file was not executable.".to_string(),
        127 => "Exit code 127, which usually means the command was not found.".to_string(),
        129..=192 => format!("Exit code {}, which usually means it was killed by {}.", code, signal_text(code - 128)),
        _ => format!("Exit code {}.", code),
    }
}
