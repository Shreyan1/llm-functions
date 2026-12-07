// Test driver: reads a scenario input on stdin, calls webFetch, prints the result.
//
// Four kinds of input. "pages" is a scripted web, {url: {status, headers, body or bytes, error}},
// so no case ever touches the network. Every result lists the requests the getter received.
//   {tool: true, max_chars?}                 the tool definition
//   {url, start?, options...}                call webFetch once
//   {urls, options...}                       call webFetch for each URL in turn
//   {task}                                   give the model the tool and run its calls, at most 6 rounds
//   {addresses}                              sort IP addresses into public and refused
// options: max_bytes, max_chars, max_redirects, timeout, allow_private.

import { readFileSync } from "node:fs";
import { isDeepStrictEqual } from "node:util";
import { isPublicAddress, webFetch, webFetchTool } from "../web_fetch.ts";
import type { Get } from "../web_fetch.ts";
import { fromEnv } from "../../../00-start-here/client/llm.ts";
import type { LLM, Message } from "../../../00-start-here/client/llm.ts";

type Page = { status?: number; headers?: Record<string, string>; body?: string; bytes?: number[]; error?: string };
type Args = {
  pages?: Record<string, Page>; max_bytes?: number; max_chars?: number; max_redirects?: number; timeout?: number;
  allow_private?: boolean;
};
type Request = { url: string; timeout: number; max_bytes: number };

const SYSTEM = "You are a helpful assistant. To read a web page, call the web_fetch tool.";
const BAD_ARGUMENTS = "web_fetch: the arguments must be a JSON object with a url string and an optional start number.";

function scriptedGet(pages: Record<string, Page>, requests: Request[]): Get {
  return async (url, timeout, maxBytes) => {
    requests.push({ url, timeout, max_bytes: maxBytes });
    const page = Object.hasOwn(pages, url) ? pages[url] : undefined;
    if (page === undefined) throw new Error("the test has no page at this address");
    if (page.error !== undefined) throw new Error(page.error);
    const body = page.bytes ? new Uint8Array(page.bytes) : new TextEncoder().encode(page.body ?? "");
    return { status: page.status ?? 200, headers: page.headers ?? {}, body: body.subarray(0, maxBytes) };
  };
}

async function fetchOne(url: string, start: number, args: Args, get: Get): Promise<{ text?: string; failed?: string }> {
  // One call: {text} or {failed} with the error text, which is written for the model.
  try {
    return { text: await webFetch(url, { start, get, maxBytes: args.max_bytes, maxChars: args.max_chars,
      maxRedirects: args.max_redirects, timeout: args.timeout, allowPrivate: args.allow_private }) };
  } catch (e) {
    return { failed: e instanceof Error ? e.message : String(e) };
  }
}

async function runModel(task: string, args: Args, get: Get, llm: LLM): Promise<Record<string, unknown>> {
  let messages: Message[] = [{ role: "system", content: SYSTEM }, { role: "user", content: task }];
  for (const roundNumber of [1, 2, 3, 4, 5, 6]) {
    const message = (await llm(messages, [webFetchTool(args.max_chars ?? 10000)])).message;
    const calls = message.tool_calls ?? [];
    if (calls.length === 0) return { rounds: roundNumber, answer: message.content };
    let call: unknown = null;
    try {
      call = JSON.parse(calls[0].function.arguments);
    } catch {
      call = null;
    }
    const isObject = typeof call === "object" && call !== null && !Array.isArray(call);
    const fields = isObject ? call as Record<string, unknown> : {};
    const start = fields.start ?? 0;
    let text = BAD_ARGUMENTS;
    if (typeof fields.url === "string" && typeof start === "number" && Number.isInteger(start)) {
      const outcome = await fetchOne(fields.url, start, args, get);
      text = outcome.text ?? outcome.failed ?? "";
    }
    // Keep only the call we answered, so every tool call has its result.
    messages = [...messages, { ...message, tool_calls: calls.slice(0, 1) },
      { role: "tool", tool_call_id: calls[0].id, content: text }];
  }
  return { rounds: 6, failed: "no answer after 6 rounds" };
}

try {
  const args = JSON.parse(readFileSync(0, "utf8"));
  const before = structuredClone(args);
  const requests: Request[] = [];
  const get = scriptedGet(args.pages ?? {}, requests);
  let result: unknown;
  if ("tool" in args) {
    result = webFetchTool(args.max_chars ?? 10000);
  } else if ("addresses" in args) {
    const addresses = args.addresses as string[];
    result = { public: addresses.filter(isPublicAddress), refused: addresses.filter((a) => !isPublicAddress(a)) };
  } else if ("task" in args) {
    result = { ...(await runModel(args.task, args, get, fromEnv())), requests };
  } else if ("urls" in args) {
    const outcomes: string[] = [];
    for (const url of args.urls as string[]) {
      const outcome = await fetchOne(url, 0, args, get);
      outcomes.push(outcome.text ?? outcome.failed ?? "");
    }
    result = { outcomes, requests };
  } else {
    result = { ...(await fetchOne(args.url, args.start ?? 0, args, get)), requests };
  }
  const changed = !isDeepStrictEqual(args, before);
  console.log(JSON.stringify(changed ? { error: "driver: the function changed its input" } : { result }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
