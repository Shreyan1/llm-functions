#!/bin/sh
# run_live.sh - run the live cases against one local model, using llama.cpp.
#
#   sh tools/run_live.sh models/Qwen3.5-2B-Q4_K_M.gguf                    every function, 3 runs per case
#   sh tools/run_live.sh models/Qwen3.5-2B-Q4_K_M.gguf --runs 5 02-context/compact
#
# Starts llama-server with a 16,000-token context and thinking switched off
# (set LLM_REASONING_BUDGET=-1 to leave thinking on), waits until the model has
# loaded, runs tools/run_tests.py --live (which writes the results into each
# function's VERIFIED file), then stops the server.
set -e
model="$1"
[ -f "$model" ] || { echo "usage: sh tools/run_live.sh path/to/model.gguf [run_tests.py arguments]"; exit 1; }
shift
cd "$(dirname "$0")/.."
port="${LLM_PORT:-8080}"
mkdir -p .build
budget="${LLM_REASONING_BUDGET:-0}"
# Thinking is switched off in the chat template. A budget of 0 alone is not enough: with a system
# message and tools, gemma-4 opened its thought block, was cut off at once and stopped with no answer.
reasoning=auto
[ "$budget" = 0 ] && reasoning=off
max_tokens="${LLM_MAX_TOKENS:-2048}"
llama-server -m "$model" --port "$port" -c 16384 --parallel 1 --no-webui --reasoning "$reasoning" --reasoning-budget "$budget" > .build/llama-server.log 2>&1 &
pid=$!
trap 'kill $pid 2>/dev/null' EXIT INT TERM
# /health answers 503 while the model loads; curl retries until it is ready.
curl -sf -o /dev/null --retry 180 --retry-delay 1 --retry-connrefused "http://127.0.0.1:$port/health" \
  || { echo "llama-server did not start; see .build/llama-server.log"; exit 1; }
case " $* " in *" --runs "*) runs="" ;; *) runs="--runs 3" ;; esac
LLM_BASE_URL="http://127.0.0.1:$port/v1" LLM_MODEL="$(basename "$model")" LLM_MAX_TOKENS="$max_tokens" \
  LLM_SERVER_NOTE="temperature 0, max output $max_tokens tokens, reasoning $reasoning, reasoning budget $budget" \
  python3 tools/run_tests.py --live --write-verified $runs "$@"
