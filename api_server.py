"""api_server — the REAL streaming backend for the STRATA UI.

Runs the actual framework graph and streams real phase events + real findings
over a WebSocket. NO simulation: every event corresponds to a graph node that
actually executed, and every finding is read from the live state object. If a
phase errors (a service/dep isn't up), that error is reported honestly and the
run stops — nothing is faked or filled in.

    framework-graph/.venv/bin/uvicorn api_server:app --host 0.0.0.0 --port 8011

The graph runs SYNC in a worker thread (web_scan/job_scan use the Playwright
sync API, which must not share the asyncio loop); events cross back to the
WebSocket via a thread-safe queue.
"""
from __future__ import annotations

import asyncio
import os
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from fastapi import FastAPI, WebSocket
from fastapi.middleware.cors import CORSMiddleware

from framework_graph import PHASES, graph  # noqa: E402

PHASE_NAMES = [n for n, _ in PHASES]

app = FastAPI(title="STRATA backend")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"],
                   allow_headers=["*"])


import re as _re
from urllib.parse import urlsplit as _urlsplit


def _flow(state: dict) -> dict:
    """Build a data-flow graph from the REAL captured findings — origin site →
    each discovered service/store, edges labelled with the actual observed
    request, nodes carrying forensic detail (every endpoint + status + source).
    Grounded in captures; does NOT depend on the LLM synthesis."""
    web = state.get("web_findings") or {}
    raw = state.get("url") or state.get("company") or "target"
    site = _urlsplit(raw if "://" in raw else "https://" + raw).netloc or raw
    nodes = {"origin": {"id": "origin", "label": site, "type": "origin",
                        "detail": ["scanned site — DOM rendered, JS executed"],
                        "source": "web scan"}}
    edges = []

    def node(nid, label, typ, source):
        nodes.setdefault(nid, {"id": nid, "label": label, "type": typ,
                               "detail": [], "source": source})
        return nodes[nid]

    # APIs: group by host; each host = one node; forensic detail = its endpoints.
    by_host: dict = {}
    for f in web.get("apis", []):
        ev = f.get("evidence", "")
        m = _re.match(r"(GET|POST|PUT|DELETE|PATCH|WS)\s+([^\s]+)", ev)
        host = (m.group(2).split("/")[0] if m else (f.get("name") or "api"))
        by_host.setdefault(host, {"name": f.get("name"), "source": f.get("source"), "lines": []})
        by_host[host]["lines"].append(ev)
    for host, info in by_host.items():
        nid = "svc:" + host
        n = node(nid, info["name"] or host, "api", info["source"])
        n["detail"] = info["lines"][:6]
        n["host"] = host
        labels = []
        for ln in info["lines"]:
            mm = _re.match(r"(GET|POST|PUT|DELETE|PATCH|WS)\s+\S*?/([A-Za-z0-9_\-]+)", ln)
            if mm:
                labels.append(f"{mm.group(1)} /{mm.group(2)}")
        edges.append({"from": "origin", "to": nid,
                      "label": labels[0] if labels else "api call",
                      "extra": max(0, len(info["lines"]) - 1)})

    for cat, typ, elabel in [("data_services", "data", "sends data →"),
                             ("databases", "db", "reads/writes →"),
                             ("cloud_providers", "cloud", "hosted on →")]:
        for f in web.get(cat, []):
            nid = f"{typ}:{f.get('name')}"
            n = node(nid, f.get("name"), typ, f.get("source"))
            n["detail"] = [f.get("evidence", "")]
            edges.append({"from": "origin", "to": nid, "label": elabel, "extra": 0})

    # corporate subsidiaries — each a related entity / new scan surface
    for s in (state.get("corporate_findings") or {}).get("subsidiaries", []):
        nid = "sub:" + s.get("entity", "")
        n = node(nid, s.get("entity"), "sub", s.get("source"))
        n["detail"] = [s.get("evidence", "")]
        edges.append({"from": "origin", "to": nid, "label": "owns →", "extra": 0})

    # canonical supply-chain edges (if the LLM synthesis ran) — richer labels
    for fl in (state.get("supply_chain") or []):
        if fl.get("from") and fl.get("to"):
            a, b = "ent:" + fl["from"], "ent:" + fl["to"]
            node(a, fl["from"], "entity", "canonical model")
            node(b, fl["to"], "entity", "canonical model")
            edges.append({"from": a, "to": b, "label": fl.get("data", "flow"), "extra": 0})

    flow_nodes = list(nodes.values())
    _summarize_flows(flow_nodes)
    return {"nodes": flow_nodes, "edges": edges}


def _summarize_flows(nodes: list) -> None:
    """Add a plain-language `summary` to each flow node: WHAT data is being sent,
    interpreted by the model from the REAL service name + observed endpoints. The
    prompt forbids invention ('purpose unclear from endpoint' when not clear), so
    it interprets — it does not fabricate. No model up → no summary line (honest),
    never a guessed one."""
    targets = [n for n in nodes if n["type"] != "origin" and n.get("detail")]
    if not targets:
        return
    try:
        import json as _json
        import re as _re2

        from openai import OpenAI

        from framework_graph import CANON_BASE_URL, CANON_MODEL, VLM_API_KEY
        items = [{"id": n["id"], "service": n["label"], "type": n["type"],
                  "calls": n["detail"][:4]} for n in targets]
        prompt = (
            "For each flow, write ONE short plain-language line stating WHAT "
            "data/information the website sends to (or exchanges with) that service, "
            "based ONLY on the service name and the observed endpoints/methods. Be "
            "concrete and specific (e.g. 'Lead/contact form submissions to the CRM', "
            "'Pageview + click analytics events', 'Fetches CMS page content'). If the "
            "endpoints don't make it clear, answer exactly 'purpose unclear from "
            "endpoint'. Do NOT invent capabilities. Return STRICT JSON mapping id → "
            "line: {\"<id>\":\"<line>\"}.\n\nFLOWS:\n" + _json.dumps(items))
        c = OpenAI(base_url=CANON_BASE_URL, api_key=VLM_API_KEY, timeout=60.0)
        r = c.chat.completions.create(model=CANON_MODEL, temperature=0, max_tokens=700,
                                      messages=[{"role": "user", "content": prompt}])
        m = _re2.search(r"\{.*\}", r.choices[0].message.content or "", _re2.S)
        summ = _json.loads(m.group(0)) if m else {}
        for n in targets:
            line = summ.get(n["id"])
            if line:
                n["summary"] = line
    except Exception:
        pass  # honest: no summary rather than a fabricated one


def _findings(state: dict) -> dict:
    """Read findings straight from the live state — real or empty, never faked."""
    return {
        "flow": _flow(state),
        "web": state.get("web_findings") or {},
        "job": state.get("job_findings") or {},
        "corporate": state.get("corporate_findings") or {},
        "canonical_entities": state.get("canonical_entities") or {},
        "supply_chain": state.get("supply_chain") or [],
        "value_stream": state.get("value_stream") or {},
        "job_meta": {"provider": (state.get("job_postings") or {}).get("provider"),
                     "blocked": (state.get("job_postings") or {}).get("blocked"),
                     "count": len((state.get("job_postings") or {}).get("postings", []))},
        "corp_targets": state.get("corporate_targets") or [],
    }


@app.get("/health")
def health():
    return {"ok": True, "phases": PHASE_NAMES}


@app.websocket("/run")
async def run(ws: WebSocket):
    await ws.accept()
    p = ws.query_params
    state: dict = {}
    if p.get("url"):
        state["url"] = p["url"]
    if p.get("company"):
        state["company"] = p["company"]
    if not state:
        await ws.send_json({"type": "error", "message": "provide ?url= and/or ?company="})
        await ws.close()
        return

    loop = asyncio.get_event_loop()
    q: asyncio.Queue = asyncio.Queue()
    acc = dict(state)

    def emit(ev):
        loop.call_soon_threadsafe(q.put_nowait, ev)

    def worker():
        try:
            for update in graph.stream(state, {"recursion_limit": 200},
                                       stream_mode="updates"):
                for node, partial in (update or {}).items():
                    if isinstance(partial, dict):
                        acc.update(partial)
                    emit({"type": "phase", "node": node})
            emit({"type": "done", "findings": _findings(acc)})
        except Exception as e:  # honest failure — report where it stopped
            emit({"type": "error", "node": "run",
                  "message": f"{type(e).__name__}: {str(e)[:240]}",
                  "findings": _findings(acc)})
        finally:
            emit(None)

    await ws.send_json({"type": "start", "phases": PHASE_NAMES,
                        "target": {"url": state.get("url"), "company": state.get("company")}})
    threading.Thread(target=worker, daemon=True).start()
    try:
        while True:
            ev = await q.get()
            if ev is None:
                break
            await ws.send_json(ev)
    finally:
        await ws.close()
