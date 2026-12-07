// system_prompt - build an agent's system prompt from its parts, in a fixed order, within a token budget.
//
//   const env = { cwd: "/src/app", os: "linux", date: "2026-12-07", git: "On main, 2 files changed" };
//   const rules = [{ path: "AGENTS.md", text: "Run the tests before you commit." }];
//   const out = buildSystemPrompt("You are a coding assistant.", env, tools, rules, 4000);
//
// Returns {prompt, tokens, trimmed}. Order: role, tools, instruction files, environment, git status.
// Trimmed first: git status, tools, instruction files (first given first), environment. Never the role.
// Independent reference code. Not the source of any product.

type Tool = { type?: string; function?: { name?: unknown; description?: string } };
type Instruction = { path?: unknown; text?: unknown };
type Trim = { part: string; action: string; removed_tokens: number };
type Section = { rank: number; heading: string; body: string };

const ENV_KEYS = ["cwd", "os", "date", "git"] as const;
const ENV_LABELS = [["cwd", "Working folder"], ["os", "Operating system"], ["date", "Date"]] as const;
const MARKER = "\n[... cut to fit the token budget]";
const encoder = new TextEncoder();

export function buildSystemPrompt(
  role: string,
  env: Record<string, unknown> | null,
  tools: Tool[] | null,
  instructions: Instruction[] | null,
  budget: number,
): { prompt: string; tokens: number; trimmed: Trim[] } {
  if (!Number.isInteger(budget) || budget <= 0) throw new Error("system_prompt: budget must be a positive integer");
  if (typeof role !== "string" || !trim(role)) throw new Error("system_prompt: role must not be empty");

  // 1. Render each section as {rank, heading, body} in prompt order. Rank is trim order.
  const sections = renderSections(env ?? {}, tools ?? [], instructions ?? []);

  // 2. Measure in UTF-8 bytes: ceil(bytes / 4) <= budget exactly when bytes <= 4 * budget.
  const head = trim(role);
  const room = 4 * budget;
  if (size(head) > room) {
    const tokens = Math.ceil(size(head) / 4);
    throw new Error("system_prompt: the role alone is " + tokens + " tokens, over the budget of " + budget);
  }
  const sizes = sections.map((s) => size(s.heading + "\n\n" + s.body));
  let total = size(head) + sizes.reduce((a, b) => a + b, 0) + 2 * sections.length; // each follows a blank line

  // 3. Trim lowest rank first; the part that crosses the limit keeps the whole lines that fit.
  const trimmed: Trim[] = [];
  const order = sections.map((_, i) => i).sort((a, b) => sections[a].rank - sections[b].rank);
  for (const i of order) {
    if (total <= room) break;
    const section = sections[i];
    const body = clip(section.body, room - (total - sizes[i]) - size(section.heading + "\n\n") - size(MARKER));
    const newSize = body ? size(section.heading + "\n\n" + body) + 2 : 0;
    trimmed.push({
      part: section.heading.slice(2),
      action: body ? "clipped" : "dropped",
      removed_tokens: Math.ceil((sizes[i] + 2 - newSize) / 4),
    });
    total += newSize - sizes[i] - 2;
    section.body = body; // "" when dropped
  }

  // 4. Join what is left, in the fixed order.
  const kept = sections.filter((s) => s.body).map((s) => s.heading + "\n\n" + s.body);
  const prompt = [head, ...kept].join("\n\n");
  return { prompt, tokens: Math.ceil(size(prompt) / 4), trimmed };
}

function renderSections(env: Record<string, unknown>, tools: Tool[], instructions: Instruction[]): Section[] {
  // Checks the parts and renders the non-empty ones; the list order is the prompt order.
  for (const [key, value] of Object.entries(env)) {
    if (!(ENV_KEYS as readonly string[]).includes(key)) {
      throw new Error("system_prompt: unknown environment fact: " + key);
    }
    if (typeof value !== "string") throw new Error("system_prompt: environment fact " + key + " must be a string");
  }
  const fact = (key: string) => trim(String(env[key] ?? ""));
  const sections: Section[] = [];
  const lines: string[] = [];
  for (const [i, tool] of tools.entries()) {
    const fn = tool.function ?? {};
    if (typeof fn.name !== "string" || !fn.name) throw new Error("system_prompt: tools[" + i + "] has no name");
    const description = trim(fn.description ?? "").split("\n")[0];
    lines.push("- " + fn.name + (description ? ": " + description : ""));
  }
  if (lines.length) sections.push({ rank: 1, heading: "# Tools", body: lines.join("\n") });
  for (const [i, item] of instructions.entries()) {
    if (typeof item.path !== "string" || !item.path || typeof item.text !== "string") {
      throw new Error("system_prompt: instructions[" + i + "] needs a path and a text");
    }
    if (trim(item.text)) { // an empty file adds nothing
      sections.push({ rank: 2, heading: "# Instructions from " + item.path, body: trim(item.text) });
    }
  }
  const envLines = ENV_LABELS.filter(([key]) => fact(key)).map(([key, label]) => label + ": " + fact(key));
  if (envLines.length) sections.push({ rank: 3, heading: "# Environment", body: envLines.join("\n") });
  if (fact("git")) { // last, because it changes most often
    sections.push({ rank: 0, heading: "# Git status", body: fact("git") });
  }
  return sections;
}

function clip(body: string, space: number): string {
  // The whole lines of body that fit in space bytes, plus MARKER; "" if not one fits.
  // Whole lines only, because half a rule can mean the opposite of the rule.
  let used = 0;
  const kept: string[] = [];
  for (const line of body.split("\n")) {
    used += size(line) + 1; // each line after the first follows a newline
    if (used > space + 1) break;
    kept.push(line);
  }
  const text = kept.join("\n").replace(/[ \t\r\n]+$/, "");
  return trim(text) ? text + MARKER : "";
}

function trim(text: string): string {
  // spaces, tabs and line breaks only, spelled out, so all three languages strip the same characters
  return text.replace(/^[ \t\r\n]+|[ \t\r\n]+$/g, "");
}

function size(text: string): number {
  return encoder.encode(text).length;
}
