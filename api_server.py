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
    _HOST = _re.compile(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}", _re.I)
    _PRIO = {"api": 0, "data": 1, "db": 2, "cloud": 3}  # observed-API wins as the node type

    def _hostkey(name, ev):
        m = _HOST.search(ev or "") or _HOST.search(name or "")
        return m.group(0).lower() if m else (name or "svc").lower()

    def _generic(label):
        return bool(_re.search(r"endpoint|REST/|API surface", label or "", _re.I))

    # ONE node per canonical host, MERGED across all four web categories — so a
    # service detected both as a runtime API and as a data-service/cloud sig
    # (e.g. Google Analytics) collapses to a single node, not two.
    host_nodes: dict = {}
    for cat, typ, elabel in [("apis", "api", "api call"),
                             ("data_services", "data", "sends data →"),
                             ("databases", "db", "reads/writes →"),
                             ("cloud_providers", "cloud", "hosted on →")]:
        for f in web.get(cat, []):
            ev, nm = f.get("evidence", ""), f.get("name") or ""
            hk = _hostkey(nm, ev)
            n = host_nodes.get(hk)
            if not n:
                n = host_nodes[hk] = {"id": "host:" + hk, "label": nm or hk, "type": typ,
                                      "detail": [], "source": f.get("source"),
                                      "_methods": [], "_elabel": elabel, "host": hk}
            if _PRIO[typ] < _PRIO.get(n["type"], 9):
                n["type"], n["_elabel"] = typ, elabel
            if _generic(n["label"]) and nm and not _generic(nm):
                n["label"] = nm                       # prefer a meaningful service name
            if ev and ev not in n["detail"]:
                n["detail"].append(ev)
            mm = _re.match(r"(GET|POST|PUT|DELETE|PATCH|WS)\s+\S*?/([A-Za-z0-9_\-]+)", ev)
            if mm:
                lab = f"{mm.group(1)} /{mm.group(2)}"
                if lab not in n["_methods"]:
                    n["_methods"].append(lab)

    for n in host_nodes.values():
        methods, elabel = n.pop("_methods"), n.pop("_elabel")
        n["detail"] = n["detail"][:6]
        nodes[n["id"]] = n
        edges.append({"from": "origin", "to": n["id"],
                      "label": methods[0] if methods else elabel,
                      "extra": max(0, (len(methods) or len(n["detail"])) - 1)})

    # corporate subsidiaries — each a related entity / new scan surface
    for s in (state.get("corporate_findings") or {}).get("subsidiaries", []):
        nid = "sub:" + s.get("entity", "")
        nodes[nid] = {"id": nid, "label": s.get("entity"), "type": "sub",
                      "detail": [s.get("evidence", "")], "source": s.get("source")}
        edges.append({"from": "origin", "to": nid, "label": "owns →", "extra": 0})

    # canonical supply-chain edges (if the LLM synthesis ran) — richer labels
    for fl in (state.get("supply_chain") or []):
        if fl.get("from") and fl.get("to"):
            for nm in (fl["from"], fl["to"]):
                nodes.setdefault("ent:" + nm, {"id": "ent:" + nm, "label": nm,
                                 "type": "entity", "detail": [], "source": "canonical model"})
            edges.append({"from": "ent:" + fl["from"], "to": "ent:" + fl["to"],
                          "label": fl.get("data", "flow"), "extra": 0})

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
            "concrete and specific, and DISTINGUISH the kind of each endpoint: "
            "geo/IP lookups, session/attribution beacons, form submissions, analytics "
            "events, asset/build fetches, auth, content fetches. Do NOT label "
            "non-content endpoints (e.g. /geo-location, /attribution, /collect) as "
            "'CMS content'. If the endpoints don't make it clear, answer exactly "
            "'purpose unclear from endpoint'. Do NOT invent capabilities. Return STRICT "
            "JSON mapping id → line: {\"<id>\":\"<line>\"}.\n\nFLOWS:\n" + _json.dumps(items))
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


def _recommendations(state: dict) -> dict:
    """Synthesize a consultant's recommendations assessment from the REAL findings.
    Every recommendation must cite the finding it rests on; the prompt forbids
    inventing systems/data not present. Returns {} if there's nothing to assess or
    the model is offline — never a fabricated assessment."""
    web = state.get("web_findings") or {}
    job = state.get("job_findings") or {}
    corp = state.get("corporate_findings") or {}
    lines = []
    for cat in ("apis", "cloud_providers", "data_services", "databases"):
        for f in (web.get(cat) or [])[:12]:
            lines.append(f"[{cat}] {f.get('name')}: {f.get('evidence')}")
    for r in (job.get("roles") or [])[:8]:
        lines.append(f"[hiring-role] {r.get('role')}")
    for t in (job.get("tech_stack") or [])[:15]:
        lines.append(f"[jd-tech/{t.get('category')}] {t.get('tech')}")
    for k in ("ownership", "subsidiaries", "ma_events"):
        for c in (corp.get(k) or [])[:6]:
            lines.append(f"[{k}] {c.get('entity')}: {c.get('evidence')}")
    if not lines:
        return {}
    company = state.get("company") or state.get("url") or "the company"
    try:
        import json as _json
        import re as _re3

        from openai import OpenAI

        from framework_graph import CANON_BASE_URL, CANON_MODEL, VLM_API_KEY
        prompt = (
            f"You are a senior automation/integration consultant pitching {company}. From "
            "the SCAN FINDINGS below, produce DIRECT, CONCRETE recommendations the client "
            "would actually PAY FOR. Each recommendation is a SPECIFIC THING TO BUILD OR DO "
            "(an integration, automation, consolidation, migration, or dashboard), tied to a "
            "NAMED system from the findings and a clear business OUTCOME.\n"
            "HARD RULES:\n"
            "- Name the actual service (e.g. 'GoHighLevel', 'GA4', 'WordPress') — never 'all "
            "endpoints' or 'the system'.\n"
            "- Each rec = a buildable deliverable + the outcome (why they'd buy it: time saved, "
            "revenue, risk removed, a capability they lack today).\n"
            "- FORBIDDEN (unsellable fluff — NEVER output these words/ideas): 'data "
            "governance', 'governance strategy', 'best practices', 'framework', 'ensure data "
            "quality', 'consistency across endpoints', 'comprehensive strategy', 'improve "
            "processes'. If a rec reads like advisory boilerplate, replace it with a concrete "
            "build.\n"
            "- Ground each in specific finding(s) in 'basis'. Do NOT invent systems not in the "
            "findings. Thin evidence → fewer recs (even 1).\n"
            "Categories: integration, automation, consolidation, migration, analytics, risk.\n"
            "Return 3–5 recommendations, highest-value first.\n"
            "STRICT JSON: {\"assessment\":\"<2-3 sentence concrete read of how their data/"
            "systems actually work>\",\"recommendations\":[{\"title\":\"<the deliverable, "
            "imperative e.g. 'Sync GoHighLevel leads into a single dashboard'>\",\"category\":"
            "\"\",\"priority\":\"high|medium|low\",\"recommendation\":\"<what you'd build, "
            "concretely>\",\"outcome\":\"<the business value they're buying>\",\"basis\":"
            "\"<finding(s) it rests on>\"}]}.\n\nFINDINGS:\n" + "\n".join(lines))
        c = OpenAI(base_url=CANON_BASE_URL, api_key=VLM_API_KEY, timeout=90.0)
        r = c.chat.completions.create(model=CANON_MODEL, temperature=0.2, max_tokens=1800,
                                      messages=[{"role": "user", "content": prompt}])
        m = _re3.search(r"\{.*\}", r.choices[0].message.content or "", _re3.S)
        out = _json.loads(m.group(0)) if m else {}
        if isinstance(out.get("recommendations"), list):
            return out
    except Exception:
        pass
    return {}


def _findings(state: dict) -> dict:
    """Read findings straight from the live state — real or empty, never faked."""
    return {
        "flow": _flow(state),
        "assessment": _recommendations(state),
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
