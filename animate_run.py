"""Render an animated run of the framework graph: stream execution, light up
each node as it fires (with its state delta), compile to MP4 + GIF.

Fully local — pygraphviz (stable dot layout) + Pillow (caption banner) + ffmpeg.
No services needed; the graph runs on stubs.

    python animate_run.py
"""

import asyncio
import os
import shutil
import subprocess

import pygraphviz as pgv
from PIL import Image, ImageDraw, ImageFont

from framework_graph import build_framework_graph

OUT_DIR = "/mnt/projects/dev/framework-graph/run_anim"
FRAMES = os.path.join(OUT_DIR, "frames")
FPS = 1.3                      # slow enough to read each delta
HOLD_LAST = 4                  # repeat final frame N times

PENDING, ACTIVE, DONE = "#ffffff", "#ffd54a", "#bfe6c2"

g = build_framework_graph()
gg = g.get_graph()             # top-level (the main flow)


def _clean(name: str) -> str:
    return name.replace("__start__", "START").replace("__end__", "END")


def build_agraph() -> pgv.AGraph:
    A = pgv.AGraph(directed=True, rankdir="TB")
    A.graph_attr.update(bgcolor="white", nodesep="0.25", ranksep="0.35", dpi="120")
    A.node_attr.update(style="filled,rounded", shape="box", fontname="Helvetica",
                       fontsize="12", fillcolor=PENDING, color="#9aa0a6", penwidth="1.2")
    A.edge_attr.update(color="#c2c6cc", arrowsize="0.7")
    for n in gg.nodes:
        A.add_node(n, label=_clean(n))
    for e in gg.edges:
        A.add_edge(e.source, e.target)
    A.layout(prog="dot")       # layout ONCE so every frame is pixel-stable
    return A


async def run_order():
    """Stream the run; return ordered [(node, [delta_keys]), ...]."""
    order = [("__start__", [])]
    async for chunk in g.astream({"recording": "demo.mp4"}, stream_mode="updates"):
        for node, delta in chunk.items():
            order.append((node, list((delta or {}).keys())))
    order.append(("__end__", []))
    return order


def caption(img_path: str, text_main: str, text_sub: str):
    """Add a fixed-height caption banner above the rendered graph."""
    graph = Image.open(img_path).convert("RGB")
    BANNER = 70
    canvas = Image.new("RGB", (graph.width, graph.height + BANNER), "white")
    canvas.paste(graph, (0, BANNER))
    d = ImageDraw.Draw(canvas)
    try:
        f1 = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 22)
        f2 = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 16)
    except Exception:
        f1 = f2 = ImageFont.load_default()
    d.rectangle([0, 0, canvas.width, BANNER], fill="#1f2430")
    d.text((20, 12), text_main, fill="#ffd54a", font=f1)
    d.text((20, 44), text_sub, fill="#cfd3da", font=f2)
    canvas.save(img_path)


def main():
    if os.path.isdir(FRAMES):
        shutil.rmtree(FRAMES)
    os.makedirs(FRAMES)

    order = asyncio.run(run_order())
    A = build_agraph()
    done = set()

    for i, (node, keys) in enumerate(order):
        for n in A.nodes():
            name = n.get_name()
            n.attr["fillcolor"] = (ACTIVE if name == node
                                   else DONE if name in done else PENDING)
            n.attr["penwidth"] = "2.6" if name == node else "1.2"
        path = os.path.join(FRAMES, f"frame_{i:03d}.png")
        A.draw(path)           # uses the fixed layout; only colours changed
        label = _clean(node)
        delta = "Δ persisted → FalkorDB" if node.startswith("persist ") else (
            "Δ " + ", ".join(keys) if keys else "—")
        caption(path, f"{i:>2}  {label}", delta)
        done.add(node)

    # hold the final frame
    last = os.path.join(FRAMES, f"frame_{len(order)-1:03d}.png")
    for j in range(HOLD_LAST):
        shutil.copy(last, os.path.join(FRAMES, f"frame_{len(order)+j:03d}.png"))

    mp4 = os.path.join(OUT_DIR, "framework_run.mp4")
    gif = os.path.join(OUT_DIR, "framework_run.gif")
    subprocess.run(["ffmpeg", "-y", "-framerate", str(FPS),
                    "-i", os.path.join(FRAMES, "frame_%03d.png"),
                    "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", mp4],
                   check=True, capture_output=True)
    palette = os.path.join(FRAMES, "pal.png")
    subprocess.run(["ffmpeg", "-y", "-i", os.path.join(FRAMES, "frame_%03d.png"),
                    "-vf", "palettegen", palette], check=True, capture_output=True)
    subprocess.run(["ffmpeg", "-y", "-framerate", str(FPS),
                    "-i", os.path.join(FRAMES, "frame_%03d.png"), "-i", palette,
                    "-lavfi", "paletteuse", gif], check=True, capture_output=True)
    print("frames:", len(order) + HOLD_LAST)
    print("MP4:", mp4)
    print("GIF:", gif)


if __name__ == "__main__":
    main()
