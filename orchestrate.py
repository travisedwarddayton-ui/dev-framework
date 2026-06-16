#!/usr/bin/env python3
"""One-command runner: discovery-call video and/or website URL → DIKW dossier
+ chat UI.

Drives the dev-framework graph phase by phase, SWAPPING the GPU model per phase
(Qwen3-Embedding-8B for `embed`, Qwen2.5-VL-7B for the vision/LLM phases) — no
co-residence, no util tuning. The graph is the product; this is the execution
harness that adds the GPU swaps the graph itself can't do mid-run.

Inputs are additive and each optional — give a video, a URL, or both:
    python orchestrate.py /path/to/discovery_call.mp4
    python orchestrate.py --url https://acme.example.com
    python orchestrate.py call.mp4 --url https://acme.example.com [--frame-limit N] [--fps F]

The `web scan` phase needs no GPU (network+CPU); it is absent from STAGE_MODEL.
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


async def run(phases, video, url, company):
    state = {}
    if video:
        state["recording"] = video
    if url:
        state["url"] = url
    if company:
        state["company"] = company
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
    ap.add_argument("video", nargs="?", help="discovery-call video (optional)")
    ap.add_argument("--url", default=None, help="website to scan (optional)")
    ap.add_argument("--company", default=None,
                    help="company name for job-board lookup (optional; else derived from --url)")
    ap.add_argument("--frame-limit", type=int, default=0, help="0 = 100% of frames")
    ap.add_argument("--fps", type=float, default=1.0)
    args = ap.parse_args()
    if not args.video and not args.url and not args.company:
        ap.error("provide a video path, --url, and/or --company (at least one input)")
    # frame config is read at import time, so set env BEFORE importing the graph
    if args.frame_limit:
        os.environ["FRAME_LIMIT"] = str(args.frame_limit)
    os.environ["FRAME_FPS"] = str(args.fps)
    sys.path.insert(0, HERE)
    from framework_graph import PHASES  # noqa: E402
    video = os.path.abspath(args.video) if args.video else None
    asyncio.run(run(PHASES, video, args.url, args.company))
