// sandbox - wrap a shell command so the operating system limits where it may write and whether it may use the network.
//
//   let tool = find_sandbox("macos", "/usr/bin")?;          // or ("linux", &env::var("PATH")?); errors if missing
//   let policy = json!({"writable": ["/home/me/project", "/tmp"], "network": false});
//   let wrapped = sandbox_command("npm test", &policy, "linux", &tool, "/bin/bash")?;  // {"argv", "profile"}
//
// Builds the argument list only: sandbox-exec with a generated profile on macOS, bwrap on Linux. Returns Err(String).
// Independent reference code. Not the source of any product.

use serde_json::{json, Value};
use std::os::unix::fs::PermissionsExt;

const PLATFORMS: [&str; 2] = ["macos", "linux"];
const TOOLS: [(&str, &str, &str); 2] = [
    ("macos", "sandbox-exec", "macOS keeps it in /usr/bin."),
    ("linux", "bwrap", "Install the bubblewrap package."),
];
const POLICY_KEYS: [&str; 2] = ["writable", "network"];
const MAX_WRITABLE: usize = 32;
// On macOS these are symbolic links into /private, and the sandbox matches the real path, so /tmp would never match.
const MACOS_LINKS: [&str; 3] = ["/tmp", "/var", "/etc"];
// Deny everything, then allow what a command line needs: Apple's base rules, running programs, reading any file,
// and writing to the null and terminal devices. Writable folders and network rules are added after this.
const BASE_PROFILE: &str = r##"(version 1)
(deny default)
(import "system.sb")
(allow process-exec process-fork)
(allow signal process-info* (target same-sandbox))
(allow file-read*)
(allow file-write* (literal "/dev/null") (literal "/dev/zero") (regex #"^/dev/tty") (subpath "/dev/fd"))
"##;
// Internet sockets, the DNS resolver's socket, and the two services that check TLS certificates and proxy settings.
// Other Unix sockets (such as Docker's) stay closed.
const NETWORK_PROFILE: &str = r#"(allow system-socket)
(allow network-outbound (remote ip) (literal "/private/var/run/mDNSResponder"))
(allow network-inbound network-bind (local ip))
(allow mach-lookup (global-name "com.apple.TrustEvaluationAgent") (global-name "com.apple.SystemConfiguration.configd"))
"#;

pub fn sandbox_command(
    command: &str,
    policy: &Value,
    platform: &str,
    tool: &str,
    shell: &str,
) -> Result<Value, String> {
    // 1. Check the arguments, so a typo can never quietly mean a looser sandbox.
    if !PLATFORMS.contains(&platform) {
        return Err("sandbox: the platform must be macos or linux.".to_string());
    }
    if command.trim().is_empty() {
        return Err("sandbox: the command is empty.".to_string());
    }
    for (name, path) in [("tool", tool), ("shell", shell)] {
        if !path.starts_with('/') {
            return Err(format!("sandbox: the {name} must be an absolute path."));
        }
    }
    let fields = policy.as_object().ok_or("sandbox: the policy must be an object with writable and network.")?;
    for key in fields.keys() {
        if !POLICY_KEYS.contains(&key.as_str()) {
            return Err(format!("sandbox: unknown policy key {key}; the keys are writable and network."));
        }
    }
    let empty = json!([]);
    let writable = match fields.get("writable").unwrap_or(&empty).as_array() {
        Some(list) if list.len() <= MAX_WRITABLE => list,
        _ => return Err(format!("sandbox: policy.writable must be a list of at most {MAX_WRITABLE} folders.")),
    };
    let not_bool = "sandbox: policy.network must be true or false.";
    let network = fields.get("network").map_or(Some(false), Value::as_bool).ok_or(not_bool)?;

    // 2. Check each writable folder: absolute, written plainly, never the whole disk.
    let folders = writable.iter().map(|path| check_folder(path, platform)).collect::<Result<Vec<&str>, String>>()?;

    // 3. macOS: a profile that denies by default, with each folder passed as a parameter, never pasted in.
    if platform == "macos" {
        let mut profile = BASE_PROFILE.to_string();
        if !folders.is_empty() {
            let rules: Vec<String> =
                (0..folders.len()).map(|i| format!("(subpath (param \"WRITABLE_{i}\"))")).collect();
            profile += &format!("(allow file-write* {})\n", rules.join(" "));
        }
        if network {
            profile += NETWORK_PROFILE;
        }
        let mut argv = vec![tool.to_string(), "-p".to_string(), profile.clone()];
        for (i, path) in folders.iter().enumerate() {
            argv.extend(["-D".to_string(), format!("WRITABLE_{i}={path}")]);
        }
        argv.extend([shell.to_string(), "-c".to_string(), command.to_string()]);
        return Ok(json!({"argv": argv, "profile": profile}));
    }

    // 4. Linux: the whole disk read-only, then each writable folder mounted again on top, writable.
    let mut argv: Vec<&str> = vec![tool, "--ro-bind", "/", "/", "--dev", "/dev", "--unshare-pid", "--proc", "/proc"];
    for path in &folders {
        argv.extend(["--bind", path, path]);
    }
    if !network {
        argv.push("--unshare-net");
    }
    argv.extend(["--die-with-parent", "--new-session", "--", shell, "-c", command]);
    Ok(json!({"argv": argv, "profile": ""}))
}

fn check_folder<'a>(path: &'a Value, platform: &str) -> Result<&'a str, String> {
    let path = path.as_str().ok_or("sandbox: each writable folder must be a string.")?;
    if path == "/" {
        return Err("sandbox: the whole file system (/) cannot be writable.".to_string());
    }
    if path.contains('\0') {
        return Err("sandbox: a writable folder contains a NUL character.".to_string());
    }
    if !path.starts_with('/') || path.split('/').skip(1).any(|part| part.is_empty() || part == "." || part == "..") {
        return Err(format!(
            "sandbox: writable folder {path} must be an absolute path with no . or .. parts and no trailing slash."
        ));
    }
    for link in MACOS_LINKS {
        if platform == "macos" && (path == link || path.starts_with(&format!("{link}/"))) {
            return Err(format!(
                "sandbox: on macOS {link} is a link to /private{link}, so write /private{path} instead."
            ));
        }
    }
    Ok(path)
}

pub fn find_sandbox(platform: &str, search_path: &str) -> Result<String, String> {
    // 5. Look for the tool in each absolute folder of the search path. A relative entry such as "." is skipped,
    //    because a program in the project folder could pose as the sandbox.
    let (_, name, hint) = TOOLS
        .iter()
        .find(|row| row.0 == platform)
        .ok_or("sandbox: the platform must be macos or linux.")?;
    for folder in search_path.split(':') {
        let path = format!("{}/{}", folder.trim_end_matches('/'), name);
        if folder.starts_with('/') && is_executable_file(&path) {
            return Ok(path);
        }
    }
    Err(format!(
        "sandbox: {name} was not found in the search path, so the command cannot run in a sandbox. {hint} \
         Ask the user before running it without one."
    ))
}

fn is_executable_file(path: &str) -> bool {
    // Any execute bit, which is what a search through PATH looks for.
    match std::fs::metadata(path) {
        Ok(meta) => meta.is_file() && meta.permissions().mode() & 0o111 != 0,
        Err(_) => false,
    }
}
