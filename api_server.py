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


def _findings(state: dict) -> dict:
    """Read findings straight from the live state — real or empty, never faked."""
    return {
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
