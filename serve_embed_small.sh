#!/usr/bin/env bash
# Serve Qwen3-Embedding-0.6B (1024-d) as an OpenAI /v1/embeddings endpoint on
# :8002 — CO-RESIDENT with the 30B chat model on the single 4090. Small enough
# (~1.2 GB fp16 weights) to share the card, so semantic retrieval is always
# available with NO swap. gpu-memory-utilization is kept low so the 30B (served
# separately with the remaining budget) keeps its weights + KV.
set -euo pipefail
export HF_HOME=/mnt/projects/cache/huggingface
VENV=/mnt/projects/dev/local-llm-server/.venv

exec "$VENV/bin/vllm" serve Qwen/Qwen3-Embedding-0.6B \
  --host 0.0.0.0 --port 8002 \
  --runner pooling \
  --served-model-name qwen3-embedding-0.6b \
  --gpu-memory-utilization 0.13 \
  --max-model-len 8192 \
  --trust-remote-code
