#!/usr/bin/env bash
# Hardened Qwen2.5-VL-7B-AWQ serve profile DEDICATED to patristic OCR (:8001).
#
# The default serve_vlm.sh died with EngineDeadError under patristic OCR load.
# Hypothesis: CUDA-graph capture + memory pressure during batched multi-image
# decode. This profile trades throughput for stability:
#   --enforce-eager        no CUDA graph capture (the prime suspect)
#   --max-num-seqs 4       small decode batch (OCR is 1 image/req anyway)
#   --gpu-memory-utilization 0.80   leave headroom; don't grab the whole card
#   --limit-mm-per-prompt image:1   one page per request
#   --max-model-len 8192   a page transcript fits easily; smaller KV cache
set -euo pipefail

MODEL=/mnt/projects/models/Qwen2.5-VL-7B-Instruct-AWQ
VENV=/mnt/projects/dev/local-llm-server/.venv

FREE=$(nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits | head -1)
if [ "${1:-}" != "--force" ] && [ "$FREE" -lt 9000 ]; then
  echo "Only ${FREE} MiB free — free the card first (stop the resident model)."
  exit 1
fi

exec "$VENV/bin/vllm" serve "$MODEL" \
  --host 0.0.0.0 --port 8001 \
  --quantization awq_marlin --dtype auto \
  --enforce-eager \
  --gpu-memory-utilization 0.80 \
  --max-model-len 8192 \
  --max-num-seqs 4 \
  --limit-mm-per-prompt '{"image": 1}' \
  --mm-processor-kwargs '{"max_pixels": 1048576}' \
  --served-model-name qwen2.5-vl-7b \
  --trust-remote-code
