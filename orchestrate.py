#!/usr/bin/env python3
"""One-command runner: discovery-call video → DIKW dossier + chat UI.

Drives the dev-framework graph phase by phase, SWAPPING the GPU model per phase
(Qwen3-Embedding-8B for `embed`, Qwen2.5-VL-7B for the vision/LLM phases) — no
co-residence, no util tuning. The graph is the product; this is the execution
harness that adds the GPU swaps the graph itself can't do mid-run.

    python orchestrate.py /path/to/discovery_call.mp4 [--frame-limit N] [--fps F]
"""
import argparse
import asyncio
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))

# Which model each phase needs resident (absent = CPU/stub, no GPU model).
STAGE_MODEL = {
    "embed": "embed",
    "analyse frames": "vlm",
    "data requirements": "vlm",
    "assemble canonical model": "vlm",
    "dossier": "vlm",
    "chat": "vlm",
}


def swap(model):
    print(f"  ↻ swap GPU → {model}", flush=True)
    subprocess.run([os.path.join(HERE, "model.sh"), model], check=False)


async def run(phases, video):
    state = {"recording": video}
    current = None
    t0 = time.time()
    for name, builder in phases:
        want = STAGE_MODEL.get(name)
        if want and want != current:
            swap(want)
            current = want
        ts = time.time()
        state = await builder().ainvoke(state, {"recursion_limit": 200})
        print(f"  ✓ {name:28s} {time.time() - ts:7.1f}s", flush=True)
    print(f"\nDONE in {(time.time() - t0) / 60:.1f} min")
    print("dossier :", state.get("dossier"))
    print("chat    :", state.get("chat_url"))
    return state


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--frame-limit", type=int, default=0, help="0 = 100% of frames")
    ap.add_argument("--fps", type=float, default=1.0)
    args = ap.parse_args()
    # frame config is read at import time, so set env BEFORE importing the graph
    if args.frame_limit:
        os.environ["FRAME_LIMIT"] = str(args.frame_limit)
    os.environ["FRAME_FPS"] = str(args.fps)
    sys.path.insert(0, HERE)
    from framework_graph import PHASES  # noqa: E402
    asyncio.run(run(PHASES, os.path.abspath(args.video)))
