"""Batch-analyse a video's frames with Qwen2.5-VL-32B-AWQ (:8001).

    python analyse_video.py <video.mp4> [--fps 1] [--scene 0.3] [--limit N]

Modes:
  --fps F     extract F frames/sec (default 1)
  --scene T   instead of fixed fps, keep only scene-change keyframes (ffmpeg
              select='gt(scene,T)'), T~0.2-0.4. Cuts redundant frames hugely.
  --limit N   cap number of frames analysed (for quick runs)

Writes results to video_test/<stem>_analyses.jsonl (one JSON per frame).
"""
import argparse
import glob
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))
from framework_graph import _vlm_describe  # noqa: E402

ROOT = os.path.dirname(__file__)


def extract(video: str, fps: float, scene: float, outdir: str) -> list:
    os.makedirs(outdir, exist_ok=True)
    for old in glob.glob(f"{outdir}/*.jpg"):
        os.remove(old)
    if scene:
        vf = f"select='gt(scene,{scene})',showinfo"
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", video,
               "-vf", vf, "-vsync", "vfr", "-qscale:v", "3", f"{outdir}/f_%05d.jpg"]
    else:
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", video,
               "-vf", f"fps={fps}", "-qscale:v", "3", f"{outdir}/f_%05d.jpg"]
    subprocess.run(cmd, check=True)
    return sorted(glob.glob(f"{outdir}/*.jpg"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--fps", type=float, default=1.0)
    ap.add_argument("--scene", type=float, default=0.0)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=16)   # concurrent VLM requests
    args = ap.parse_args()

    stem = os.path.splitext(os.path.basename(args.video))[0]
    outdir = os.path.join(ROOT, "video_test", "frames")
    frames = extract(args.video, args.fps, args.scene, outdir)
    if args.limit:
        frames = frames[:args.limit]
    out_path = os.path.join(ROOT, "video_test", f"{stem}_analyses.jsonl")

    print(f"frames to analyse: {len(frames)} (workers={args.workers}) -> {out_path}",
          flush=True)
    t0 = time.time()

    def analyse_one(arg):
        i, f = arg
        ts = time.time()
        try:
            rec = _vlm_describe(f)
        except Exception as e:
            rec = {"frame": f, "error": str(e)[:200]}
        rec["i"] = i
        rec["latency_s"] = round(time.time() - ts, 1)
        return rec

    from concurrent.futures import ThreadPoolExecutor
    done = 0
    with open(out_path, "w") as fh, ThreadPoolExecutor(max_workers=args.workers) as ex:
        for rec in ex.map(analyse_one, enumerate(frames)):   # yields in input order
            fh.write(json.dumps(rec) + "\n")
            fh.flush()
            done += 1
            if done % 50 == 0 or done == len(frames):
                el = time.time() - t0
                eta = el / done * (len(frames) - done)
                print(f"  {done}/{len(frames)}  elapsed {el/60:.1f}m  eta {eta/60:.1f}m",
                      flush=True)
    print(f"DONE {len(frames)} frames in {(time.time()-t0)/60:.1f} min -> {out_path}",
          flush=True)


if __name__ == "__main__":
    main()
