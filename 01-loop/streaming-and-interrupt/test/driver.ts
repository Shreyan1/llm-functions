// Test driver: feeds readStream a scripted list of chunks (or, with "request", a real streamed reply).
// Prints the reply, every piece shown live, how many reads were made and whether the stream was closed.

import { readFileSync } from "node:fs";
import { readStream, type StreamReader } from "../streaming_and_interrupt.ts";

type Args = {
  chunks?: string[]; chunk_size?: number; stop_after?: number; fail_after?: number;
  max_bytes?: number; max_chunks?: number; request?: unknown[];
};
const seen = { reads: 0, closed: false };

// The chunks as bytes; with chunk_size, the same bytes cut every chunk_size bytes, even inside a character.
function scriptedChunks(args: Args): Uint8Array[] {
  const encoder = new TextEncoder();
  let data = (args.chunks ?? []).map((c) => encoder.encode(c));
  const size = args.chunk_size ?? 0;
  if (size > 0) {
    const whole = new Uint8Array(Buffer.concat(data));
    data = [];
    for (let i = 0; i < whole.length; i += size) data.push(whole.slice(i, i + size));
  }
  return data;
}

// Live cases: a real request with "stream": true.
async function openStream(args: Args): Promise<StreamReader> {
  if (args.request === undefined) {
    const chunks = scriptedChunks(args);
    return {
      read: async () => {
        seen.reads++;
        const failed = seen.reads > (args.fail_after ?? 1_000_000);
        if (failed) throw new Error("fake_stream: the connection was reset");
        return seen.reads <= chunks.length ? { done: false, value: chunks[seen.reads - 1] } : { done: true };
      },
      cancel: async () => {
        seen.closed = true;
      },
    };
  }
  const env = process.env;
  const base = (env.LLM_BASE_URL ?? "http://localhost:8080/v1").replace(/\/+$/, "");
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (env.LLM_API_KEY) headers["Authorization"] = "Bearer " + env.LLM_API_KEY;
  const model = env.LLM_MODEL ?? "local";
  const body = JSON.stringify({ model, messages: args.request, temperature: 0, stream: true });
  const response = await fetch(base + "/chat/completions", { method: "POST", headers, body });
  if (!response.body) throw new Error("driver: the response has no body");
  const reader = response.body.getReader();
  return {
    read: async () => {
      seen.reads++;
      return await reader.read();
    },
    cancel: async () => {
      seen.closed = true;
      await reader.cancel();
    },
  };
}

try {
  const args: Args = JSON.parse(readFileSync(0, "utf8"));
  const before = structuredClone(args);
  const pieces: [string, string][] = [];
  const reply = await readStream(await openStream(args), {
    onText: (kind, text) => pieces.push([kind, text]),
    shouldStop: () => seen.reads >= (args.stop_after ?? 1_000_000),
    maxBytes: args.max_bytes ?? 10_000_000,
    maxChunks: args.max_chunks ?? 100_000,
  });
  const shown = pieces.filter(([kind]) => kind === "content").map(([, text]) => text).join("");
  let result: unknown = { reply, pieces, reads: seen.reads, closed: seen.closed };
  if (args.request !== undefined) { // a real reply is long: report whether the live pieces add up to the content
    result = { reply, shown_matches: shown === reply.message.content, closed: seen.closed };
  }
  const same = JSON.stringify(args) === JSON.stringify(before);
  console.log(JSON.stringify(same ? { result } : { error: "driver: the function changed its input" }));
} catch (e) {
  console.log(JSON.stringify({ error: e instanceof Error ? e.message : String(e) }));
}
