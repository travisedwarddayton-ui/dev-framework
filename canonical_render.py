"""Render the canonical model's two output diagrams:
  1) Data Ontology     — canonical entity types + typed relationships (+ real instances)
  2) Data Flow Diagram — the information supply chain in DFD notation (+ real flows)

Pure pygraphviz; writes PNG (preview) + SVG (crisp for video). With a real
`model` (entities + chain) the diagrams show the actual call; otherwise the
canonical template shape is rendered.
"""
import os

import pygraphviz as pgv

OUT_DIR = os.path.join(os.path.dirname(__file__), "video_test", "diagrams")

ONTOLOGY_ENTITIES = ["DataSource", "Dataset", "Transformation",
                     "InformationProduct", "Consumer", "Control", "Actor", "System"]
ONTOLOGY_RELATIONS = [
    ("Actor", "System", "operates"),
    ("System", "DataSource", "hosts"),
    ("DataSource", "Dataset", "produces"),
    ("Transformation", "Dataset", "consumes"),
    ("Transformation", "Dataset", "derives"),
    ("Dataset", "InformationProduct", "composes"),
    ("InformationProduct", "Consumer", "served_to"),
    ("Control", "Transformation", "governs"),
    ("Control", "DataSource", "governs"),
]

# Fallback DFD template (used when there are no real flows yet).
DFD_NODES = [("Source", "external"), ("Acquire", "process"),
             ("Transform", "process"), ("Store", "datastore"),
             ("Serve", "process"), ("Consume", "external")]
DFD_FLOWS = [("Source", "Acquire", "raw data"), ("Acquire", "Transform", "ingested"),
             ("Transform", "Store", "processed"), ("Store", "Serve", "stored"),
             ("Serve", "Consume", "information product")]

# DFD shape/colour per canonical entity type.
TYPE_SHAPE = {
    "DataSource": ("box", "#fde7c7", "#c77f2a"),
    "System": ("box3d", "#fde7c7", "#c77f2a"),
    "Actor": ("box", "#fde7c7", "#c77f2a"),
    "Consumer": ("box", "#fde7c7", "#c77f2a"),
    "Dataset": ("cylinder", "#e7e0ff", "#6a4fb0"),
    "Transformation": ("ellipse", "#dcf0dc", "#3a7d3a"),
    "InformationProduct": ("note", "#dcf0dc", "#3a7d3a"),
    "Control": ("hexagon", "#f5d0d0", "#b03a3a"),
}


def _wrap(text, width=24):
    """Word-wrap into multi-line label text for a note box."""
    words = (text or "").split()
    lines, cur = [], ""
    for w in words:
        if len(cur) + len(w) + 1 > width:
            if cur:
                lines.append(cur)
            cur = w
        else:
            cur = (cur + " " + w).strip()
    if cur:
        lines.append(cur)
    return "\n".join(lines)


def _names(items):
    out = []
    for i in items or []:
        nm = i.get("name") if isinstance(i, dict) else str(i)
        if nm:
            out.append(nm)
    return out


def render_ontology(model=None, out_dir=OUT_DIR) -> str:
    os.makedirs(out_dir, exist_ok=True)
    entities = (model or {}).get("entities") or {}
    A = pgv.AGraph(directed=True, rankdir="LR")
    A.graph_attr.update(bgcolor="white", label="Data Ontology", labelloc="t",
                        fontname="Helvetica-Bold", fontsize="20", splines="spline")
    A.node_attr.update(style="filled,rounded", shape="box", fillcolor="#e6f0ff",
                       color="#3b6fb0", fontname="Helvetica", fontsize="13",
                       penwidth="1.6")
    for ent in ONTOLOGY_ENTITIES:
        names = _names(entities.get(ent))
        label = ent if not names else ent + "\n" + "\n".join(f"• {n}" for n in names[:4])
        A.add_node(ent, label=label)
    for s, t, rel in ONTOLOGY_RELATIONS:
        A.add_edge(s, t, label=rel, fontsize="10", color="#6b7280",
                   fontcolor="#374151")
    png = os.path.join(out_dir, "data_ontology.png")
    A.layout(prog="dot")
    A.draw(png)
    A.draw(os.path.join(out_dir, "data_ontology.svg"))
    return png


def render_dataflow(model=None, out_dir=OUT_DIR) -> str:
    os.makedirs(out_dir, exist_ok=True)
    chain = (model or {}).get("chain") or []
    A = pgv.AGraph(directed=True, rankdir="LR")
    A.graph_attr.update(bgcolor="white", label="Data Flow Diagram", labelloc="t",
                        fontname="Helvetica-Bold", fontsize="20")
    A.node_attr.update(fontname="Helvetica", fontsize="13", penwidth="1.6",
                       style="filled")
    if not chain:
        fb = {"external": ("box", "#fde7c7", "#c77f2a"),
              "process": ("ellipse", "#dcf0dc", "#3a7d3a"),
              "datastore": ("cylinder", "#e7e0ff", "#6a4fb0")}
        for name, kind in DFD_NODES:
            sh, fill, col = fb[kind]
            A.add_node(name, shape=sh, fillcolor=fill, color=col)
        for s, t, lbl in DFD_FLOWS:
            A.add_edge(s, t, label=lbl, fontsize="10", color="#374151")
    else:
        added = set()

        def add(name, typ):
            if name and name not in added:
                sh, fill, col = TYPE_SHAPE.get(typ, ("box", "#eeeeee", "#888888"))
                A.add_node(name, shape=sh, fillcolor=fill, color=col)
                added.add(name)

        for f in chain:
            add(f.get("from"), f.get("from_type"))
            add(f.get("to"), f.get("to_type"))
            A.add_edge(f.get("from"), f.get("to"), label=f.get("data", ""),
                       fontsize="10", color="#374151")
    png = os.path.join(out_dir, "data_flow_diagram.png")
    A.layout(prog="dot")
    A.draw(png)
    A.draw(os.path.join(out_dir, "data_flow_diagram.svg"))
    return png


def render_value_stream(model=None, out_dir=OUT_DIR, name="value_stream") -> str:
    """SAFe-style Development Value Stream: trigger → operational value-stream
    steps (chevrons) → value, with enabling systems below linked to the steps
    they support. model = {trigger, steps:[...], value, systems:[{name,steps:[i]}]}.
    """
    m = model or {}
    steps = m.get("steps", []) or []
    systems = m.get("systems", []) or []
    A = pgv.AGraph(directed=True, rankdir="TB")
    A.graph_attr.update(bgcolor="white", label="Development Value Stream",
                        labelloc="t", fontname="Helvetica-Bold", fontsize="20",
                        nodesep="0.04", ranksep="0.6")

    def _nd(x):  # accept "name" or {"name","desc"}
        return (x.get("name", ""), x.get("desc", "")) if isinstance(x, dict) else (x, "")

    def _note(nid, text, parent, above=True):
        """A small dashed-linked description box next to `parent`."""
        A.add_node(nid, label=_wrap(text, 24), shape="note", style="filled",
                   fillcolor="#fffbe6", color="#d9c97a", fontname="Helvetica",
                   fontsize="9")
        a, b = (nid, parent) if above else (parent, nid)
        A.add_edge(a, b, style="dashed", arrowhead="none", color="#c9b96a")

    A.add_node("trigger", label=m.get("trigger", "Need"), shape="box",
               style="filled", fillcolor="white", color="#3a7d3a",
               fontname="Helvetica-Bold", fontsize="13", penwidth="2.4")
    step_ids, desc_ids = [], []
    for i, s in enumerate(steps):
        nm, desc = _nd(s)
        sid = f"s{i}"
        step_ids.append(sid)
        A.add_node(sid, label=nm, shape="cds", style="filled", fillcolor="#aebc4f",
                   color="#8a9a3a", fontname="Helvetica", fontsize="12",
                   width="1.7", height="1.0")
        if desc:
            did = f"d{i}"
            desc_ids.append(did)
            _note(did, desc, sid, above=True)
    A.add_node("value", label=m.get("value", "Value"), shape="box",
               style="filled", fillcolor="white", color="#2a7d6a",
               fontname="Helvetica-Bold", fontsize="13", penwidth="2.4")

    row = ["trigger"] + step_ids + ["value"]
    for a, b in zip(row, row[1:]):
        A.add_edge(a, b, arrowhead="none", color="#c2c6cc")
    A.add_subgraph(row, name="vs_row", rank="same")
    if desc_ids:
        A.add_subgraph(desc_ids, name="desc_row", rank="same")

    sys_ids, sysdesc_ids = [], []
    for j, sysd in enumerate(systems):
        nid = f"sys{j}"
        sys_ids.append(nid)
        A.add_node(nid, label=sysd.get("name", ""), shape="box", style="filled",
                   fillcolor="#3d6b73", color="#2a4d53", fontcolor="white",
                   fontname="Helvetica-Bold", fontsize="12")
        for si in sysd.get("steps", []):
            try:                       # LLM may return step indices as strings
                si = int(si)
            except (ValueError, TypeError):
                continue
            if 0 <= si < len(step_ids):
                A.add_edge(step_ids[si], nid, arrowhead="none", color="#9aa0a6")
        if sysd.get("desc"):
            did = f"sd{j}"
            sysdesc_ids.append(did)
            _note(did, sysd["desc"], nid, above=False)
    if sys_ids:
        A.add_subgraph(sys_ids, name="sys_row", rank="same")
    if sysdesc_ids:
        A.add_subgraph(sysdesc_ids, name="sysdesc_row", rank="same")

    png = os.path.join(out_dir, f"{name}.png")
    os.makedirs(out_dir, exist_ok=True)
    A.layout(prog="dot")
    A.draw(png)
    A.draw(os.path.join(out_dir, f"{name}.svg"))
    return png


# Reference loan value stream (matches the SAFe figure) for verification.
LOAN_VALUE_STREAM = {
    "trigger": "Loan need",
    "steps": ["Attract customer", "Quick rate quote", "Complete loan application",
              "Eligibility decision and underwriting", "Extend loan terms",
              "Award loan", "Setup payment terms", "Repay money", "Close loan"],
    "value": "Loan repayment with interest",
    "systems": [{"name": "Channels", "steps": [0]},
                {"name": "Loan Origination System", "steps": [1, 2]},
                {"name": "Credit Scoring System", "steps": [3]},
                {"name": "Core Banking", "steps": [4, 5, 6, 7, 8]}],
}


if __name__ == "__main__":
    print(render_ontology())
    print(render_dataflow())
    print(render_value_stream(LOAN_VALUE_STREAM, name="value_stream_loan"))
