// workflow - run a fixed plan of steps in order, each a fresh model task that can use earlier results by name.
//
//   const plan = [{ name: "find", task: "Find where the port is set. Report the file and line." },
//                 { name: "verify", task: "Check this claim by reading the file: {find}", check: true }];
//   const out = await workflow(plan, runStep);   // runStep(name, task) => the step's answer as text
//
// runStep throws to fail a step. Returns {results, stop_reason, stopped_at, report}.
// Independent reference code. Not the source of any product.

export type Step = { name: string; task: string; check?: boolean };
export type StepResult = { name: string; text: string; verdict: string | null };
export type WorkflowResult = {
  results: StepResult[]; stop_reason: string; stopped_at: string | null; report: string;
};
type RunStep = (name: string, task: string) => string | Promise<string>;

const NAME_CHARS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-";
const CHECK_NOTE =
  "\n\nThis step is a check. Start your reply with PASS or FAIL, then give the reason in one or two sentences.";
const DONE = "All steps ran.";
const WHY = { // why the run stopped, for the report
  check_failed: "the check failed",
  check_unclear: "the check did not start or end with PASS or FAIL",
  step_error: "the step failed: ",
} as const;
type Stop = keyof typeof WHY;

export async function workflow(
  steps: Step[],
  runStep: RunStep,
  { maxSteps = 10, maxCarryChars = 4000 } = {},
): Promise<WorkflowResult> {
  // 1. Check the whole plan before any step runs.
  checkPlan(steps, maxSteps, maxCarryChars);
  const results: StepResult[] = [];
  const texts = new Map<string, string>(); // step name -> its full answer
  for (const [i, step] of steps.entries()) {
    // 2. Fill in earlier results by name, each clipped so no step's task grows without limit.
    let task = fill(step.task, texts, maxCarryChars);
    const isCheck = step.check === true;
    if (isCheck) task += CHECK_NOTE;

    // 3. Run the step as its own fresh task. A failure stops the run; earlier results are kept.
    let text: string;
    try {
      text = ((await runStep(step.name, task)) || "").trim();
    } catch (e) {
      return stop(steps, i, results, "step_error", e instanceof Error ? e.message : String(e), maxCarryChars);
    }
    if (!text) { // a blank answer would be carried into later steps as if it were a result
      return stop(steps, i, results, "step_error", "it returned no text", maxCarryChars);
    }
    const verdict = isCheck ? readVerdict(text) : null;
    results.push({ name: step.name, text, verdict });
    texts.set(step.name, text);

    // 4. A check that fails, or gives no clear verdict, stops the run.
    if (verdict === "fail") return stop(steps, i, results, "check_failed", "", maxCarryChars);
    if (verdict === "unclear") return stop(steps, i, results, "check_unclear", "", maxCarryChars);
  }
  return { results, stop_reason: "done", stopped_at: null, report: DONE };
}

// Every mistake in the plan is found here, so a bad plan never runs half-way.
function checkPlan(steps: Step[], maxSteps: number, maxCarryChars: number): void {
  if (maxSteps < 1) throw new Error("workflow: max_steps must be 1 or more");
  if (maxCarryChars < 1) throw new Error("workflow: max_carry_chars must be 1 or more");
  if (steps.length === 0) throw new Error("workflow: the plan has no steps");
  if (steps.length > maxSteps) {
    throw new Error("workflow: the plan has " + steps.length + " steps, more than max_steps (" + maxSteps + ")");
  }
  const where = new Map<string, number>(); // step name -> its index
  for (const [i, step] of steps.entries()) {
    const at = "workflow: step " + (i + 1);
    const value: unknown = step;
    if (typeof value !== "object" || value === null || Array.isArray(value) ||
        typeof step.name !== "string" || typeof step.task !== "string") {
      throw new Error(at + ' must be an object with a "name" string and a "task" string');
    }
    const name = step.name;
    if (!name || [...name].some((c) => !NAME_CHARS.includes(c))) {
      throw new Error(at + ' name "' + name + '" may use only letters, digits, _ and -');
    }
    if (!step.task.trim()) throw new Error(at + ' ("' + name + '") has a blank task');
    if (typeof (step.check ?? false) !== "boolean") {
      throw new Error(at + ' ("' + name + '") "check" must be true or false');
    }
    if (where.has(name)) throw new Error('workflow: two steps are named "' + name + '"');
    where.set(name, i);
  }
  // Steps run in list order and may only use results from before them, so a cycle cannot occur.
  for (const [i, step] of steps.entries()) {
    const at = "workflow: step " + (i + 1) + ' ("' + step.name + '") refers to {';
    for (const [, , ref] of references(step.task)) {
      const j = where.get(ref);
      if (j === undefined) throw new Error(at + ref + "}, but no step has that name");
      if (j === i) throw new Error(at + ref + "}, its own result");
      if (j > i) throw new Error(at + ref + "}, a later step. A step can use only the results of steps before it");
    }
  }
}

// [start, end, name] of each {name} in the task. Braces around anything else are plain text.
function references(task: string): [number, number, string][] {
  const found: [number, number, string][] = [];
  let i = 0;
  while (i < task.length) {
    const start = task.indexOf("{", i);
    const end = start >= 0 ? task.indexOf("}", start + 1) : -1;
    if (end < 0) break;
    const name = task.slice(start + 1, end);
    if (name && [...name].every((c) => NAME_CHARS.includes(c))) {
      found.push([start, end + 1, name]);
      i = end + 1;
    } else {
      i = start + 1; // "{a {b}": the name may start at a later brace
    }
  }
  return found;
}

// The task with each {name} replaced by that step's answer, clipped to cap characters.
function fill(task: string, texts: Map<string, string>, cap: number): string {
  const parts: string[] = [];
  let last = 0;
  for (const [start, end, name] of references(task)) {
    parts.push(task.slice(last, start), clip(texts.get(name) ?? "", cap));
    last = end;
  }
  return parts.join("") + task.slice(last);
}

function clip(text: string, cap: number): string {
  const chars = Array.from(text); // code points, not UTF-16 units
  if (chars.length <= cap) return text;
  return chars.slice(0, cap).join("") + "\n[... " + (chars.length - cap) + " more characters not shown]";
}

// "pass" or "fail" from the first word, else from the last word; small models often reason first.
function readVerdict(text: string): string {
  const words = text.split(/\s+/).filter((w) => w);
  for (const word of [words[0], words[words.length - 1]]) {
    const letters = word.replace(/[^A-Za-z]/g, "").toLowerCase(); // "**PASS**:" -> "pass"
    if (letters === "pass" || letters === "fail") return letters;
  }
  return "unclear";
}

// The result when a step stops the run: what ran, where it stopped, and why, in one report.
function stop(
  steps: Step[], i: number, results: StepResult[], stopReason: Stop, error: string, cap: number,
): WorkflowResult {
  const name = steps[i].name;
  const notRun = steps.slice(i + 1).map((s) => s.name).join(", ") || "none";
  let report = "Stopped at step " + (i + 1) + " of " + steps.length + ' ("' + name + '") because ' +
    WHY[stopReason] + error.replace(/\.+$/, "") + ". Steps not run: " + notRun + ".";
  if (stopReason !== "step_error") report += "\n\nThe check said:\n" + clip(results[results.length - 1].text, cap);
  return { results, stop_reason: stopReason, stopped_at: name, report };
}
