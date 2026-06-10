"""Chrome-free graph viewer — renders the pipeline as pan/zoom SVG (no Studio
panes, no LangSmith). Produces overview.svg (the 12-stage end-to-end flow),
detail.svg (everything expanded) and a self-contained viewer.html.
"""
import os

import pygraphviz as pgv

from framework_graph import PHASES, build_framework_graph

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "video_test", "diagrams")

STAGE_DESC = {
    "capture": "ffmpeg frames + whisper transcript",
    "embed": "4096-d text + image vectors → FalkorDB",
    "analyse frames": "Qwen2.5-VL: OCR · secrets · UI walkthrough",
    "principles": "modularity · security · idempotency · scalability",
    "information requirements": "COBIT 5 quality criteria",
    "data requirements": "5 V's + types/sources/processing/consumers",
    "flows": "business → information flows",
    "generate": "a LangGraph per information flow",
    "gates": "Qwen builds quality gates → verify",
    "assemble canonical model": "ontology + DFD + value stream",
    "dossier": "DIKW PDF + LLM diagram descriptions",
    "chat": "talk-to-the-requirements web UI",
}


def render_overview():
    A = pgv.AGraph(directed=True, rankdir="TB")
    A.graph_attr.update(bgcolor="white", nodesep="0.35", ranksep="0.5")
    A.node_attr.update(shape="box", style="filled,rounded", fillcolor="#e6f0ff",
                       color="#3b6fb0", fontname="Helvetica", fontsize="13",
                       penwidth="1.6")
    A.edge_attr.update(color="#9aa0a6", arrowsize="0.8")
    prev = None
    for name, _ in PHASES:
        A.add_node(name, label=f"{name}\n{STAGE_DESC.get(name, '')}")
        if prev:
            A.add_edge(prev, name)
        prev = name
    A.layout(prog="dot")
    A.draw(os.path.join(OUT, "overview.svg"))


def render_detail():
    gg = build_framework_graph().get_graph(xray=True)
    A = pgv.AGraph(directed=True, rankdir="TB")
    A.graph_attr.update(bgcolor="white", nodesep="0.18", ranksep="0.4")
    A.node_attr.update(shape="box", style="filled,rounded", fillcolor="#f2f0ff",
                       color="#9aa0a6", fontname="Helvetica", fontsize="9")
    for n in gg.nodes:
        nid = str(n)
        label = nid.split(":")[-1].replace("__start__", "start").replace("__end__", "end")
        A.add_node(nid, label=label)
    for e in gg.edges:
        A.add_edge(str(e.source), str(e.target), color="#c9ccd1", arrowsize="0.5")
    A.layout(prog="dot")
    A.draw(os.path.join(OUT, "detail.svg"))


HTML = """<!doctype html><html><head><meta charset=utf-8><title>dev-framework — flow</title>
<style>
 html,body{margin:0;height:100%;background:#f4f6f8;overflow:hidden;
   font-family:-apple-system,Segoe UI,Helvetica,sans-serif}
 #bar{position:fixed;top:12px;left:12px;z-index:10;display:flex;gap:8px}
 button{background:#fff;color:#2a4d53;border:1px solid #2a4d53;border-radius:8px;
   padding:8px 14px;cursor:pointer;font-size:14px}
 button.on{background:#3d6b73;color:#fff;border-color:#3d6b73}
 #stage{width:100vw;height:100vh;cursor:grab;overflow:hidden}
 #stage svg{transform-origin:0 0}
 #hint{position:fixed;bottom:10px;right:14px;color:#8a9099;font-size:12px}
</style></head><body>
<div id=bar>
 <button id=ov class=on>Overview</button>
 <button id=dt>Detail</button>
 <button id=ft>Fit</button>
</div>
<div id=stage></div>
<div id=hint>drag to pan · scroll to zoom</div>
<script>
let scale=1,tx=0,ty=0,svg=null;const stage=document.getElementById('stage');
const apply=()=>{if(svg)svg.style.transform=`translate(${tx}px,${ty}px) scale(${scale})`;};
function fit(){if(!svg)return;const vb=svg.viewBox.baseVal;const W=innerWidth,H=innerHeight;
  scale=Math.min(W/vb.width,(H-20)/vb.height)*0.92;
  tx=(W-vb.width*scale)/2;ty=Math.max(60,(H-vb.height*scale)/2);apply();}
async function load(f,btn){const t=await(await fetch(f+'?'+Date.now())).text();
  stage.innerHTML=t;svg=stage.querySelector('svg');
  svg.removeAttribute('width');svg.removeAttribute('height');
  document.querySelectorAll('#bar button').forEach(b=>b.classList.remove('on'));
  if(btn)btn.classList.add('on');fit();}
let drag=false,sx,sy;
stage.onmousedown=e=>{drag=true;sx=e.clientX-tx;sy=e.clientY-ty;stage.style.cursor='grabbing';};
onmouseup=()=>{drag=false;stage.style.cursor='grab';};
onmousemove=e=>{if(drag){tx=e.clientX-sx;ty=e.clientY-sy;apply();}};
stage.addEventListener('wheel',e=>{e.preventDefault();const d=e.deltaY<0?1.12:0.89;
  tx=e.clientX-(e.clientX-tx)*d;ty=e.clientY-(e.clientY-ty)*d;scale*=d;apply();},{passive:false});
document.getElementById('ov').onclick=e=>load('overview.svg',e.target);
document.getElementById('dt').onclick=e=>load('detail.svg',e.target);
document.getElementById('ft').onclick=fit;
onresize=fit;load('overview.svg',document.getElementById('ov'));
</script></body></html>"""


def main():
    os.makedirs(OUT, exist_ok=True)
    render_overview()
    render_detail()
    with open(os.path.join(OUT, "viewer.html"), "w") as f:
        f.write(HTML)
    print("viewer -> http://deathstar:8090/viewer.html")


if __name__ == "__main__":
    main()
