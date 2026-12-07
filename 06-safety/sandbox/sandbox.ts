// sandbox - wrap a shell command so the operating system limits where it may write and whether it may use the network.
//
//   const tool = findSandbox("macos", "/usr/bin");            // or ("linux", process.env.PATH); throws if missing
//   const policy = { writable: ["/home/me/project", "/tmp"], network: false };
//   const wrapped = sandboxCommand("npm test", policy, "linux", tool);   // -> { argv: [...], profile: "" }
//
// Builds the argument list only: sandbox-exec with a generated profile on macOS, bwrap on Linux. Throws Error.
// Independent reference code. Not the source of any product.

import { accessSync, constants, statSync } from "node:fs";

type Wrapped = { argv: string[]; profile: string };

const PLATFORMS = ["macos", "linux"] as const;
const TOOLS = [["macos", "sandbox-exec", "macOS keeps it in /usr/bin."],
  ["linux", "bwrap", "Install the bubblewrap package."]] as const;
const POLICY_KEYS = ["writable", "network"] as const;
const MAX_WRITABLE = 32;
// On macOS these are symbolic links into /private, and the sandbox matches the real path, so /tmp would never match.
const MACOS_LINKS = ["/tmp", "/var", "/etc"] as const;
// Deny everything, then allow what a command line needs: Apple's base rules, running programs, reading any file,
// and writing to the null and terminal devices. Writable folders and network rules are added after this.
const BASE_PROFILE = `(version 1)
(deny default)
(import "system.sb")
(allow process-exec process-fork)
(allow signal process-info* (target same-sandbox))
(allow file-read*)
(allow file-write* (literal "/dev/null") (literal "/dev/zero") (regex #"^/dev/tty") (subpath "/dev/fd"))
`;
// Internet sockets, the DNS resolver's socket, and the two services that check TLS certificates and proxy settings.
// Other Unix sockets (such as Docker's) stay closed.
const NETWORK_PROFILE = `(allow system-socket)
(allow network-outbound (remote ip) (literal "/private/var/run/mDNSResponder"))
(allow network-inbound network-bind (local ip))
(allow mach-lookup (global-name "com.apple.TrustEvaluationAgent") (global-name "com.apple.SystemConfiguration.configd"))
`;

export function sandboxCommand(command: string, policy: unknown, platform: string, tool: string,
  shell = "/bin/bash"): Wrapped {
  // 1. Check the arguments, so a typo can never quietly mean a looser sandbox.
  if (!(PLATFORMS as readonly string[]).includes(platform)) {
    throw new Error("sandbox: the platform must be macos or linux.");
  }
  if (typeof command !== "string" || !command.trim()) throw new Error("sandbox: the command is empty.");
  for (const [name, path] of [["tool", tool], ["shell", shell]]) {
    if (typeof path !== "string" || !path.startsWith("/")) {
      throw new Error("sandbox: the " + name + " must be an absolute path.");
    }
  }
  if (typeof policy !== "object" || policy === null || Array.isArray(policy)) {
    throw new Error("sandbox: the policy must be an object with writable and network.");
  }
  for (const key of Object.keys(policy)) {
    if (!(POLICY_KEYS as readonly string[]).includes(key)) {
      throw new Error("sandbox: unknown policy key " + key + "; the keys are writable and network.");
    }
  }
  const fields = policy as { writable?: unknown; network?: unknown };
  const writable = Object.hasOwn(fields, "writable") ? fields.writable : []; // a null is refused, not a default
  const network = Object.hasOwn(fields, "network") ? fields.network : false;
  if (!Array.isArray(writable) || writable.length > MAX_WRITABLE) {
    throw new Error("sandbox: policy.writable must be a list of at most " + MAX_WRITABLE + " folders.");
  }
  if (typeof network !== "boolean") throw new Error("sandbox: policy.network must be true or false.");

  // 2. Check each writable folder: absolute, written plainly, never the whole disk.
  const folders = writable.map((path: unknown) => checkFolder(path, platform));

  // 3. macOS: a profile that denies by default, with each folder passed as a parameter, never pasted in.
  if (platform === "macos") {
    let profile = BASE_PROFILE;
    if (folders.length > 0) {
      const rules = folders.map((_, i) => '(subpath (param "WRITABLE_' + i + '"))').join(" ");
      profile += "(allow file-write* " + rules + ")\n";
    }
    if (network) profile += NETWORK_PROFILE;
    const argv = [tool, "-p", profile];
    folders.forEach((path, i) => argv.push("-D", "WRITABLE_" + i + "=" + path));
    return { argv: [...argv, shell, "-c", command], profile };
  }

  // 4. Linux: the whole disk read-only, then each writable folder mounted again on top, writable.
  const argv = [tool, "--ro-bind", "/", "/", "--dev", "/dev", "--unshare-pid", "--proc", "/proc"];
  for (const path of folders) argv.push("--bind", path, path);
  if (!network) argv.push("--unshare-net");
  return { argv: [...argv, "--die-with-parent", "--new-session", "--", shell, "-c", command], profile: "" };
}

function checkFolder(path: unknown, platform: string): string {
  if (typeof path !== "string") throw new Error("sandbox: each writable folder must be a string.");
  if (path === "/") throw new Error("sandbox: the whole file system (/) cannot be writable.");
  if (path.includes("\0")) throw new Error("sandbox: a writable folder contains a NUL character.");
  const parts = path.split("/");
  if (!path.startsWith("/") || parts.slice(1).some((part) => part === "" || part === "." || part === "..")) {
    throw new Error("sandbox: writable folder " + path +
      " must be an absolute path with no . or .. parts and no trailing slash.");
  }
  for (const link of MACOS_LINKS) {
    if (platform === "macos" && (path === link || path.startsWith(link + "/"))) {
      throw new Error("sandbox: on macOS " + link + " is a link to /private" + link +
        ", so write /private" + path + " instead.");
    }
  }
  return path;
}

export function findSandbox(platform: string, searchPath: string): string {
  // 5. Look for the tool in each absolute folder of the search path. A relative entry such as "." is skipped,
  //    because a program in the project folder could pose as the sandbox.
  const row = TOOLS.find((entry) => entry[0] === platform);
  if (row === undefined) throw new Error("sandbox: the platform must be macos or linux.");
  const [, name, hint] = row;
  for (const folder of searchPath.split(":")) {
    const path = folder.replace(/\/+$/, "") + "/" + name;
    if (folder.startsWith("/") && isExecutableFile(path)) return path;
  }
  throw new Error("sandbox: " + name + " was not found in the search path, so the command cannot run in a sandbox. " +
    hint + " Ask the user before running it without one.");
}

function isExecutableFile(path: string): boolean {
  try {
    accessSync(path, constants.X_OK);
    return statSync(path).isFile();
  } catch {
    return false; // missing, or not executable
  }
}
