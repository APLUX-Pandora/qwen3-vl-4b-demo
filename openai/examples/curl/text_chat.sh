#!/usr/bin/env sh
set -eu
BASE_URL="${OPENAI_BASE_URL:-http://localhost:7860/v1}"
API_KEY="${OPENAI_API_KEY:-local}"
MODEL="${OPENAI_MODEL:-qwen3-vl-4b}"

curl -sS "$BASE_URL/chat/completions" \
  -H "Authorization: Bearer $API_KEY" \
  -H "Content-Type: application/json" \
  -d "{
    \"model\": \"$MODEL\",
    \"messages\": [{\"role\": \"user\", \"content\": \"What is the capital of France? Answer in one short sentence.\"}],
    \"max_tokens\": 64,
    \"temperature\": 1.0,
    \"top_p\": 1.0,
    \"top_k\": 40,
    \"repetition_penalty\": 1.0,
    \"presence_penalty\": 2.0
  }"
printf "\n"
