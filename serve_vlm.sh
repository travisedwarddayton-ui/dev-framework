#!/usr/bin/env bash
# Serve Qwen2.5-VL-7B-AWQ for the framework's 'analyse frames' step (port 8001).
#
# ~7 GB of weights — fits the 24 GB 4090 with room to spare for CUDA graphs,
# batching and higher-res frames. Still can't co-reside with the 30B coder
# (~28 GB combined), so it replaces the coder on the card while serving.
set -euo pipefail

MODEL=/mnt/projects/models/Qwen2.5-VL-7B-Instruct-AWQ
VENV=/mnt/projects/dev/local-llm-server/.venv          # reuse the coder's vLLM env

FREE=$(nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits | head -1)
if [ "${1:-}" != "--force" ] && [ "$FREE" -lt 9000 ]; then
  echo "Only ${FREE} MiB free — free the card first (e.g. stop the 30B coder)."
  exit 1
fi

# 7B has headroom: graphs ON (no --enforce-eager), real batching (max-num-seqs),
# longer context and ~1 MP frames for solid OCR.
exec "$VENV/bin/vllm" serve "$MODEL" \
  --host 0.0.0.0 --port 8001 \
  --quantization awq_marlin --dtype auto \
  --gpu-memory-utilization 0.88 \
  --max-model-len 16384 \
  --max-num-seqs 16 \
  --limit-mm-per-prompt '{"image": 4}' \
  --mm-processor-kwargs '{"max_pixels": 1048576}' \
  --served-model-name qwen2.5-vl-7b \
  --trust-remote-code
