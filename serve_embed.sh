#!/usr/bin/env bash
# Serve Qwen3-Embedding-8B (4096-d) as an OpenAI /v1/embeddings endpoint on :8002.
# Embedding models need no KV cache, so they're light. Swap onto the card with
# model.sh (which frees whatever's resident first).
set -euo pipefail

export HF_HOME=/mnt/projects/cache/huggingface          # model is cached here
VENV=/mnt/projects/dev/local-llm-server/.venv

FREE=$(nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits | head -1)
if [ "${1:-}" != "--force" ] && [ "$FREE" -lt 18000 ]; then
  echo "Only ${FREE} MiB free — run 'model.sh embed' (it frees the card first)."
  exit 1
fi

exec "$VENV/bin/vllm" serve Qwen/Qwen3-Embedding-8B \
  --host 0.0.0.0 --port 8002 \
  --runner pooling \
  --served-model-name qwen3-embedding-8b \
  --gpu-memory-utilization 0.85 \
  --max-model-len 8192 \
  --trust-remote-code
