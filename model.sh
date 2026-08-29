#!/usr/bin/env bash
# Swap which LLM owns the 4090 — no co-residence, no util tuning. Stops the
# resident GPU model, starts the requested one, waits until it answers.
#
#   model.sh vlm     Qwen2.5-VL-7B        analyse frames           :8001
#   model.sh embed   Qwen3-Embedding-8B   embed stage (4096-d)     :8002
#   model.sh coder   Qwen3-Coder-30B      assembly reasoning       :8000
#   model.sh status  show what's resident
set -uo pipefail
HERE=/mnt/projects/dev/framework-graph

stop_gpu() {
  for p in $(nvidia-smi --query-compute-apps=pid --format=csv,noheader 2>/dev/null); do
    sudo kill -9 "$p" 2>/dev/null || true
  done
  for _ in $(seq 1 25); do
    free=$(nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits | head -1)
    [ "$free" -gt 18000 ] && { echo "card free (${free} MiB)"; return 0; }
    sleep 2
  done
  echo "warning: card not fully freed"; return 0
}

wait_ready() {  # $1=url
  for _ in $(seq 1 90); do
    curl -s -o /dev/null --max-time 2 "$1" 2>/dev/null && { echo "ready: $1"; return 0; }
    sleep 3
  done
  echo "timeout waiting for $1"; return 1
}

case "${1:-}" in
  vlm)
    stop_gpu
    ( cd "$HERE" && nohup ./serve_vlm.sh > /tmp/vlm-serve.log 2>&1 & )
    wait_ready http://127.0.0.1:8001/v1/models ;;
  vlmocr)
    stop_gpu
    ( cd "$HERE" && nohup ./serve_vlm_ocr.sh > /tmp/vlmocr-serve.log 2>&1 & )
    wait_ready http://127.0.0.1:8001/v1/models ;;
  embed)
    stop_gpu
    ( cd "$HERE" && nohup ./serve_embed.sh > /tmp/embed-serve.log 2>&1 & )
    wait_ready http://127.0.0.1:8002/v1/models ;;
  coder)
    stop_gpu
    # Same env as the vllm-chat.service toolparser.conf drop-in — the swap
    # path must not silently strip tool calling / context / VRAM headroom
    # (hermes parser for Hermes-Agent + cao; 0.89 leaves room for hhem-gate).
    TOOL_PARSER=hermes MAX_MODEL_LEN=24576 GPU_MEM_UTIL=0.89 \
      nohup /mnt/projects/dev/local-llm-server/serve.sh > /tmp/coder-serve.log 2>&1 &
    wait_ready http://127.0.0.1:8000/v1/models ;;
  status)
    nvidia-smi --query-gpu=memory.used,memory.free --format=csv,noheader
    for p in 8000 8001 8002; do
      id=$(curl -s --max-time 2 "http://127.0.0.1:$p/v1/models" 2>/dev/null | grep -oE '"id":"[^"]*"' | head -1)
      echo "  :$p -> ${id:-down}"
    done ;;
  *) echo "usage: model.sh <vlm|embed|coder|status>"; exit 1 ;;
esac
