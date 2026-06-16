"""Development-framework graph — a LangGraph that models the pipeline which
turns a discovery call into structured engineering knowledge.

    discovery call
      → capture       (ffmpeg frames + ASR transcript)
      → index         (Qwen3.6 4096-d multimodal embeddings → FalkorDB)
      → requirements  (Claude reads FalkorDB → data-eng + business reqs)
      → principles    (modularity · security · idempotency · scalability)
      → flows         (Claude → business flows → information flows)
      → generate      (Claude authors one LangGraph per information flow — fan-out)
      → gates         (Qwen 27B builds quality gates → Claude verifies — refine loop)
      → persist       (store generated LangGraphs in FalkorDB as reusable knowledge)

This is the REPRESENTATIONAL build: node bodies are faithful stubs so the whole
framework renders in LangGraph Studio with full drill-down, needs no services,
and runs deterministically for screen recording. Each phase is a *subgraph* so
it expands on double-click. Swap stub bodies for real calls to make it execute.
"""

from __future__ import annotations

import base64
import glob
import os
import subprocess
from operator import add
from typing import Annotated, TypedDict

from langgraph.graph import StateGraph, START, END
from langgraph.constants import Send


def _merge(a: dict, b: dict) -> dict:
    """Reducer so the four parallel principle nodes can each write their slice
    of `engineering_principles` without clobbering one another."""
    return {**(a or {}), **(b or {})}


def _keep(a, b):
    """Keep-last reducer. A phase subgraph with parallel paths to its END emits
    pass-through channels once per branch when used as a node; this collapses
    those duplicate (identical) writes instead of raising InvalidUpdateError."""
    return b if b is not None else a


# ──────────────────────────────────────────────────────────────────────
# Shared state — the artifact accreting through every phase. Plain pass-through
# keys use the _keep reducer so parallel-terminal subgraphs fan in cleanly.
# ──────────────────────────────────────────────────────────────────────
class FrameworkState(TypedDict, total=False):
    recording: Annotated[str, _keep]            # discovery-call video
    url: Annotated[str, _keep]                  # website to scan (optional, peer input)
    frames: Annotated[list, _keep]              # ffmpeg frame refs
    transcript: Annotated[str, _keep]           # ASR output
    web_observations: Annotated[dict, _keep]    # raw crawl: pages/headers/dns/tls/assets/probes
    web_findings: Annotated[dict, _merge]       # {apis, cloud_providers, data_services, databases}
    scan_features: Annotated[dict, _merge]      # which web-scan detectors fired (visible)
    company: Annotated[str, _keep]              # company name for job/corporate lookup (optional)
    job_postings: Annotated[dict, _keep]        # raw job-board search result (postings + block state)
    job_findings: Annotated[dict, _merge]       # {roles, tech_stack, missions} from postings
    job_features: Annotated[dict, _merge]       # which job-scan detectors fired (visible)
    corporate_raw: Annotated[dict, _keep]       # raw corporate-graph result (wikidata/news/filings)
    corporate_findings: Annotated[dict, _merge] # {ownership, subsidiaries, ma_events}
    corporate_targets: Annotated[list, _keep]   # related-entity domains = NEW scan surfaces (fan-out)
    corp_features: Annotated[dict, _merge]      # which corporate-scan detectors fired (visible)
    frame_analyses: Annotated[list, _keep]      # Qwen2.5-VL analysis of EVERY frame (100%)
    frame_features: Annotated[dict, _merge]     # which extraction features fired (visual)
    kg_nodes: Annotated[list, _keep]            # embedded multimodal nodes in FalkorDB
    embeddings: Annotated[dict, _merge]         # vector counts/refs: text_4096 + image
    data_eng_requirements: Annotated[dict, _merge]   # COBIT 5 info-quality assessment
    data_requirements: Annotated[dict, _merge]        # 5 V's + types/sources/processing/consumers
    business_requirements: Annotated[list, _keep]    # Claude — business reqs
    engineering_principles: Annotated[dict, _merge]   # the non-negotiables
    business_flows: Annotated[list, _keep]      # Claude — identified business flows
    information_flows: Annotated[list, _keep]    # Claude — derived information flows
    generated_langgraphs: Annotated[list, add]  # one per information flow (fan-in)
    quality_gates: Annotated[list, _keep]       # Qwen-built gates
    verification: Annotated[dict, _keep]        # Claude verdict on gate outputs
    refine_count: Annotated[int, _keep]         # bounds the verify→rebuild loop
    stored_refs: Annotated[list, _keep]         # FalkorDB knowledge refs
    persisted: Annotated[dict, _merge]           # per-stage outputs persisted to FalkorDB
    canonical_entities: Annotated[dict, _keep]   # normalized canonical technical entities
    supply_chain: Annotated[list, _keep]         # information supply-chain (value chain) links
    evidence_bundle: Annotated[str, _keep]       # gathered evidence text for assembly
    value_stream: Annotated[dict, _keep]         # SAFe operational value-stream view
    canonical_model: Annotated[dict, _merge]     # assembled canonical model → FalkorDB
    diagrams: Annotated[dict, _merge]            # rendered outputs: ontology + DFD paths
    diagram_descriptions: Annotated[dict, _keep]  # LLM descriptions of each diagram
    dossier: Annotated[str, _keep]               # path to the compiled DIKW dossier PDF
    chat_url: Annotated[str, _keep]              # URL of the launched chat-with-requirements UI
    _active_flow: Annotated[str, _keep]          # fan-out scratch: current flow


# ──────────────────────────────────────────────────────────────────────
# Per-stage persistence — each stage is followed (in the TOP-LEVEL flow) by a
# 'persist … to FalkorDB' node, so every stage's artifact visibly accretes into
# the knowledge graph (idempotent upsert keyed by stage).
# ──────────────────────────────────────────────────────────────────────
def _persist_stage(stage: str):
    def persist(state: FrameworkState) -> dict:
        return {"persisted": {stage: f"falkordb::stage/{stage}"}}
    return persist


# ──────────────────────────────────────────────────────────────────────
# ❶ capture — discovery call → frames + transcript (parallel)
# ──────────────────────────────────────────────────────────────────────
def ingest_sources(state: FrameworkState) -> dict:
    """Root-artifact intake. Inputs are ADDITIVE and each optional: a
    discovery-call `recording` and/or a website `url`. Absent sources no-op
    downstream (the video branches fall back to placeholders; the web-scan phase
    returns empty findings), so the representational graph still runs with
    neither. The URL is normalised + SSRF-validated here; an unsafe/empty URL is
    dropped (recorded as a scan error later) rather than fetched."""
    out = {"recording": state.get("recording") or "discovery_call.mp4"}
    raw = state.get("url")
    if raw:
        from web_scan import validate_url
        norm, err = validate_url(raw, os.environ.get("SCAN_ALLOW_PRIVATE") == "1")
        out["url"] = norm if not err else ""
    return out


# Real frame extraction (env-overridable). When `recording` is a real video
# file, capture runs ffmpeg; otherwise it falls back to placeholder frames so
# the representational graph still runs without a video.
FRAME_FPS = float(os.environ.get("FRAME_FPS", "1"))
FRAME_LIMIT = int(os.environ.get("FRAME_LIMIT", "0"))        # 0 = all frames (100%)
FRAMES_DIR = os.environ.get(
    "FRAMES_DIR",
    os.path.join(os.path.dirname(__file__), "video_test", "graph_frames"))


def extract_frames(state: FrameworkState) -> dict:
    """ffmpeg: extract frames from the recording at FRAME_FPS. Returns real frame
    file paths; falls back to placeholders when there's no real video."""
    rec = state.get("recording", "")
    if not (isinstance(rec, str) and os.path.isfile(rec)):
        return {"frames": ["frame_0001", "frame_0002", "frame_0003"]}
    os.makedirs(FRAMES_DIR, exist_ok=True)
    for old in glob.glob(os.path.join(FRAMES_DIR, "*.jpg")):
        os.remove(old)
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", rec,
           "-vf", f"fps={FRAME_FPS}", "-qscale:v", "3"]
    if FRAME_LIMIT:
        cmd += ["-frames:v", str(FRAME_LIMIT)]
    cmd += [os.path.join(FRAMES_DIR, "f_%05d.jpg")]
    subprocess.run(cmd, check=True)
    return {"frames": sorted(glob.glob(os.path.join(FRAMES_DIR, "*.jpg")))}


# ASR config (env-overridable). Runs on CPU — the GPU is held by the VLM.
WHISPER_MODEL = os.environ.get("WHISPER_MODEL", "small")
WHISPER_DEVICE = os.environ.get("WHISPER_DEVICE", "cpu")
WHISPER_COMPUTE = os.environ.get("WHISPER_COMPUTE", "int8")
TRANSCRIPT_DIR = os.environ.get(
    "TRANSCRIPT_DIR", os.path.join(os.path.dirname(__file__), "video_test"))

_WHISPER = None


def _get_whisper():
    global _WHISPER
    if _WHISPER is None:
        from faster_whisper import WhisperModel
        _WHISPER = WhisperModel(WHISPER_MODEL, device=WHISPER_DEVICE,
                                compute_type=WHISPER_COMPUTE,
                                cpu_threads=os.cpu_count() or 8)
    return _WHISPER


def extract_transcript(state: FrameworkState) -> dict:
    """ASR: extract the recording's audio and transcribe it (faster-whisper).
    Saves a timestamped transcript (.txt + .jsonl segments) to TRANSCRIPT_DIR and
    returns the full text in state. Falls back to a placeholder if no real video."""
    import json as _json
    rec = state.get("recording", "")
    if not (isinstance(rec, str) and os.path.isfile(rec)):
        return {"transcript": "[00:00] …discovery-call transcript…"}
    os.makedirs(TRANSCRIPT_DIR, exist_ok=True)
    stem = os.path.splitext(os.path.basename(rec))[0]
    wav = os.path.join(TRANSCRIPT_DIR, f"{stem}.16k.wav")
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", rec,
                    "-vn", "-ac", "1", "-ar", "16000", wav], check=True)
    segments, _info = _get_whisper().transcribe(wav, vad_filter=True)
    jsonl = os.path.join(TRANSCRIPT_DIR, f"{stem}_transcript.jsonl")
    txt = os.path.join(TRANSCRIPT_DIR, f"{stem}_transcript.txt")
    parts = []
    with open(jsonl, "w") as jf, open(txt, "w") as tf:
        for s in segments:
            seg = {"start": round(s.start, 2), "end": round(s.end, 2),
                   "text": s.text.strip()}
            jf.write(_json.dumps(seg) + "\n")
            mm, ss = divmod(int(s.start), 60)
            tf.write(f"[{mm:02d}:{ss:02d}] {seg['text']}\n")
            parts.append(seg["text"])
    return {"transcript": " ".join(parts)}


def build_capture() -> StateGraph:
    g = StateGraph(FrameworkState)
    g.add_node("ingest_sources", ingest_sources)
    g.add_node("extract_frames", extract_frames)
    g.add_node("extract_transcript", extract_transcript)
    g.add_edge(START, "ingest_sources")
    g.add_edge("ingest_sources", "extract_frames")         # parallel branches
    g.add_edge("ingest_sources", "extract_transcript")
    g.add_edge("extract_frames", END)
    g.add_edge("extract_transcript", END)
    return g.compile()


# ──────────────────────────────────────────────────────────────────────
# ❶b web scan — if a `url` is given, crawl the site (bounded, same-origin,
# SSRF-guarded) and collect its technical surface. ONE heavy node does the work
# (`crawl_site`); the four things we look for — APIs · cloud providers · data
# services · databases — are reified as four sibling DETECTOR nodes so the graph
# *shows what it looks for* (Axiom IV). Each detector writes its slice of
# `web_findings` (the disjoint-key `_merge` channel) and a ✓ into
# `scan_features`. Every finding is grounded: {name, evidence, source}. No GPU.
# With no url / no network it degrades to empty findings — representational-green.
# ──────────────────────────────────────────────────────────────────────
def crawl_site(state: FrameworkState) -> dict:
    """Heavy node: bounded same-origin crawl of `url` → raw observations. Returns
    an empty (well-formed) observations dict when no url is present so the four
    detectors below are uniform and never special-case absence."""
    url = state.get("url")
    if not url:
        return {"web_observations": {"start_url": None, "pages": [],
                "asset_hosts": [], "endpoints": [], "conn_strings": [],
                "dns": {}, "tls": {}, "api_probes": {}, "errors": ["no url provided"]}}
    from web_scan import crawl
    return {"web_observations": crawl(url)}


# The four detector categories — the reified taxonomy (Axiom IV). Each maps to a
# function in web_scan.py and the `web_findings` key it populates.
WEB_DETECTORS = [
    ("detect APIs", "apis", "detect_apis"),
    ("detect cloud providers", "cloud_providers", "detect_cloud_providers"),
    ("detect data services", "data_services", "detect_data_services"),
    ("detect databases", "databases", "detect_databases"),
]


def _make_detector(key: str, fn_name: str):
    """One detector = one node. Grounded extraction over `web_observations` into
    `web_findings[key]`; records that it fired in `scan_features`."""
    def detector(state: FrameworkState) -> dict:
        import web_scan
        obs = state.get("web_observations") or {}
        findings = getattr(web_scan, fn_name)(obs)
        return {"web_findings": {key: findings},
                "scan_features": {key: "✓"}}
    return detector


def build_web_scan() -> StateGraph:
    """crawl_site (heavy) → 4 sibling detector nodes (visible taxonomy) → END.
        START → crawl_site ─┬→ detect APIs            → END
                            ├→ detect cloud providers → END
                            ├→ detect data services   → END
                            └→ detect databases       → END
    """
    g = StateGraph(FrameworkState)
    g.add_node("crawl_site", crawl_site)
    g.add_edge(START, "crawl_site")
    for label, key, fn_name in WEB_DETECTORS:
        g.add_node(label, _make_detector(key, fn_name))
        g.add_edge("crawl_site", label)
        g.add_edge(label, END)
    return g.compile()


# ──────────────────────────────────────────────────────────────────────
# ❶c job scan — what is the company hiring for? Job postings are dense
# technical signal (required stacks, infra, data stores). Discover the company
# (from the web scan or an explicit `company`), pull its postings from the job
# board (Indeed search path; logic in job_scan.py, pluggable backend), and mine
# them. The three things asked for — ROLES · TECH STACKS · POSITION MISSION —
# are reified as sibling detector nodes (Axiom IV). No GPU. Fails gracefully:
# a bot-challenge → blocked flag + empty findings, never fabricated. With no
# discoverable company it no-ops — representational-green.
# ──────────────────────────────────────────────────────────────────────
JOB_MAX_POSTINGS = int(os.environ.get("JOB_MAX_POSTINGS", "15"))


def fetch_job_postings(state: FrameworkState) -> dict:
    """Heavy node: resolve the company, query the job board, return raw postings.
    Empty (well-formed) result when no company is discoverable."""
    import job_scan
    from web_scan import _cfg
    company = state.get("company") or job_scan.derive_company(
        state.get("url", ""), state.get("web_observations") or {})
    if not company:
        return {"job_postings": {"company": None, "postings": [], "blocked": False,
                                 "note": "no company discoverable"}}
    return {"job_postings": job_scan.search(company, _cfg(), JOB_MAX_POSTINGS)}


# The three detector categories asked for, each mapping to a job_scan function
# and the job_findings key it populates.
JOB_DETECTORS = [
    ("extract roles", "roles", "extract_roles"),
    ("extract tech stack", "tech_stack", "extract_tech_stack"),
    ("extract position mission", "missions", "extract_position_mission"),
]


def _make_job_detector(key: str, fn_name: str):
    """One detector = one node. Grounded extraction over the postings into
    job_findings[key]; records that it fired in job_features."""
    def detector(state: FrameworkState) -> dict:
        import job_scan
        postings = (state.get("job_postings") or {}).get("postings", [])
        return {"job_findings": {key: getattr(job_scan, fn_name)(postings)},
                "job_features": {key: "✓"}}
    return detector


def build_job_scan() -> StateGraph:
    """fetch_job_postings (heavy) → 3 sibling detectors (visible taxonomy) → END.
        START → fetch_job_postings ─┬→ extract roles            → END
                                    ├→ extract tech stack       → END
                                    └→ extract position mission → END
    """
    g = StateGraph(FrameworkState)
    g.add_node("fetch_job_postings", fetch_job_postings)
    g.add_edge(START, "fetch_job_postings")
    for label, key, fn_name in JOB_DETECTORS:
        g.add_node(label, _make_job_detector(key, fn_name))
        g.add_edge("fetch_job_postings", label)
        g.add_edge(label, END)
    return g.compile()


# ──────────────────────────────────────────────────────────────────────
# ❶d corporate scan — the M&A / corporate-graph surface. Ownership and M&A are
# requirements signal (integration / migration / consolidation) AND a surface
# expander: every parent / subsidiary / acquired entity is itself a new company
# to scan (its domain → corporate_targets, which can fan back into web/job scan).
# Free authoritative sources (Wikidata + GDELT news + SEC EDGAR); logic in
# corporate_scan.py; no GPU. Three reified detectors (ownership · subsidiaries ·
# M&A events). Empty + graceful when the company isn't notable/public.
# ──────────────────────────────────────────────────────────────────────
def fetch_corporate(state: FrameworkState) -> dict:
    """Heavy node: resolve the company and query the corporate-graph sources.
    Also emits related-entity domains as NEW scan targets (the recursive surface)."""
    import corporate_scan
    import job_scan
    from web_scan import _cfg
    company = state.get("company") or job_scan.derive_company(
        state.get("url", ""), state.get("web_observations") or {})
    if not company:
        return {"corporate_raw": {"company": None, "wikidata": {"relations": []},
                                  "news": [], "filings": []}, "corporate_targets": []}
    raw = corporate_scan.search(company, _cfg())
    return {"corporate_raw": raw, "corporate_targets": corporate_scan.scan_targets(raw)}


CORP_DETECTORS = [
    ("detect ownership", "ownership", "detect_ownership"),
    ("detect subsidiaries", "subsidiaries", "detect_subsidiaries"),
    ("detect M&A events", "ma_events", "detect_ma_events"),
]


def _make_corp_detector(key: str, fn_name: str):
    def detector(state: FrameworkState) -> dict:
        import corporate_scan
        raw = state.get("corporate_raw") or {}
        return {"corporate_findings": {key: getattr(corporate_scan, fn_name)(raw)},
                "corp_features": {key: "✓"}}
    return detector


def build_corporate_scan() -> StateGraph:
    """fetch_corporate (heavy) → 3 sibling detectors (visible taxonomy) → END.
        START → fetch_corporate ─┬→ detect ownership    → END
                                 ├→ detect subsidiaries → END
                                 └→ detect M&A events   → END
    """
    g = StateGraph(FrameworkState)
    g.add_node("fetch_corporate", fetch_corporate)
    g.add_edge(START, "fetch_corporate")
    for label, key, fn_name in CORP_DETECTORS:
        g.add_node(label, _make_corp_detector(key, fn_name))
        g.add_edge("fetch_corporate", label)
        g.add_edge(label, END)
    return g.compile()


# ──────────────────────────────────────────────────────────────────────
# ❷ analyse frames — local VLM (Qwen2.5-VL-32B-AWQ on the 4090) describes
# EVERY frame (100%, no keyframe dedup): caption + OCR + diagram/entity
# extraction as structured JSON for the knowledge graph. Calls the vLLM
# OpenAI-compatible endpoint the model is served on (default :8001).
# ──────────────────────────────────────────────────────────────────────
VLM_DISPLAY = "Qwen2.5-VL-7B-AWQ"
VLM_MODEL = os.environ.get("VLM_MODEL", "qwen2.5-vl-7b")     # vLLM served-model-name
VLM_BASE_URL = os.environ.get("VLM_BASE_URL", "http://127.0.0.1:8001/v1")
VLM_API_KEY = os.environ.get("VLM_API_KEY", "sk-local-vlm")
VLM_PROMPT = (
    "This is a frame from a screen-share / discovery call where someone may be "
    "demonstrating a workflow to be automated. Capture BOTH sensitive data and "
    "the UI interaction state. Look EXPLICITLY for PASSWORDS, URLs, USERNAMES, "
    "NAMES (people/companies), and NUMBERS (account numbers, IDs, phone numbers, "
    "amounts) — as well as IPs, emails, API keys, tokens, connection strings, "
    "file paths, env vars and commands. Return STRICT JSON only:\n"
    '{"caption": "<short>",'
    ' "full_text": "<verbatim on-screen text / OCR>",'
    ' "sensitive": [{"type": "password|url|username|name|number|ip|email|'
    'api_key|token|connection_string|path|env|command|other", "value": "<exact>"}],'
    ' "ui": {"app": "<application or website>",'
    ' "window_title": "<title-bar text>",'
    ' "cursor_xy": [x, y],'
    ' "cursor_on": "<UI element under the mouse pointer>",'
    ' "focused_element": "<control being clicked / in focus>",'
    ' "buttons": ["<visible button / tab / menu names>"],'
    ' "action": "<the single step performed in this frame, e.g. click Save>"}}.'
    " cursor_xy = approximate pixel location of the mouse pointer, or null if not"
    " visible. Use empty list/empty string when a field is absent.")


def _parse_vlm(text: str) -> dict:
    import json
    import re
    m = re.search(r"\{.*\}", text or "", re.S)
    if m:
        try:
            return json.loads(m.group(0))
        except Exception:
            pass
    return {}


def _vlm_describe(frame) -> dict:
    """Call the VLM on one frame (image path/URL or placeholder); return the raw
    text plus parsed structured fields (sensitive findings flagged)."""
    from openai import OpenAI
    client = OpenAI(base_url=VLM_BASE_URL, api_key=VLM_API_KEY, timeout=120.0)
    content = [{"type": "text", "text": VLM_PROMPT}]
    if isinstance(frame, str) and os.path.isfile(frame):
        with open(frame, "rb") as fh:
            b64 = base64.b64encode(fh.read()).decode()
        content.append({"type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})
    resp = client.chat.completions.create(
        model=VLM_MODEL, temperature=0, max_tokens=768,
        messages=[{"role": "user", "content": content}])
    txt = resp.choices[0].message.content
    parsed = _parse_vlm(txt)
    sensitive = parsed.get("sensitive") or []
    return {"frame": frame, "caption": parsed.get("caption", ""),
            "full_text": parsed.get("full_text", ""), "sensitive": sensitive,
            "has_sensitive": bool(sensitive), "ui": parsed.get("ui", {}),
            "analysis": txt}


VLM_WORKERS = int(os.environ.get("VLM_WORKERS", "16"))


def vlm_analyse_frames(state: FrameworkState) -> dict:
    """Analyse 100% of captured frames with the VLM (no dedup), batched across
    VLM_WORKERS concurrent requests. Per-frame errors are captured, not raised."""
    from concurrent.futures import ThreadPoolExecutor
    frames = state.get("frames", [])
    out = [None] * len(frames)

    def one(pair):
        i, f = pair
        try:
            return i, _vlm_describe(f)
        except Exception as e:
            return i, {"frame": f, "error": str(e)[:160]}

    done = 0
    with ThreadPoolExecutor(max_workers=VLM_WORKERS) as ex:
        for i, rec in ex.map(one, enumerate(frames)):
            out[i] = rec
            done += 1
            if frames and (done % 100 == 0 or done == len(frames)):
                print(f"      analyse frames: {done}/{len(frames)}", flush=True)
    return {"frame_analyses": out}


# The features the VLM extracts from each frame — made visible as nodes so the
# graph shows WHAT we are looking for (the VLM node does the actual work).
SENSITIVE_TYPES = ["password", "url", "username", "name", "number", "ip",
                   "email", "api_key", "token", "connection_string", "path",
                   "env", "command"]
UI_FIELDS = ["app", "window_title", "cursor_xy", "cursor_on", "focused_element",
             "buttons", "action"]


def _make_feature(name: str):
    """Representational feature node — visualises one extracted field. Writes to
    a merge channel so parallel feature branches fan in cleanly."""
    def feature(state: FrameworkState) -> dict:
        return {"frame_features": {name: "✓"}}
    return feature


def _feature_subgraph(items: list) -> StateGraph:
    g = StateGraph(FrameworkState)
    for it in items:
        g.add_node(it, _make_feature(it))
        g.add_edge(START, it)
        g.add_edge(it, END)
    return g.compile()


def build_analyse_frames() -> StateGraph:
    """VLM extraction node, then the extracted features shown as nodes:
        caption · OCR/full-text · sensitive data (11 types) · UI walkthrough (7 fields)."""
    g = StateGraph(FrameworkState)
    vlm = f"VLM analyse 100% of frames ({VLM_DISPLAY})"
    g.add_node(vlm, vlm_analyse_frames)                      # the real extraction
    g.add_node("caption", _make_feature("caption"))
    g.add_node("OCR / full text", _make_feature("ocr"))
    g.add_node("sensitive data", _feature_subgraph(SENSITIVE_TYPES))   # → 11 secret types
    g.add_node("UI walkthrough", _feature_subgraph(UI_FIELDS))         # → 7 UI fields
    g.add_edge(START, vlm)
    for feat in ("caption", "OCR / full text", "sensitive data", "UI walkthrough"):
        g.add_edge(vlm, feat)
        g.add_edge(feat, END)
    return g.compile()


# ──────────────────────────────────────────────────────────────────────
# ❷b embed — vectorise the captured content into FalkorDB (runs right after
# capture). Two embedding kinds as visible nodes:
#   • embed_text_4096        — 4096-d text vectors (Qwen3-Embedding-8B) of the
#                              transcript
#   • embed_image_multimodal — CLIP-style image vectors for each frame
# Real-ready: calls the embedder endpoints when up; counts otherwise.
# ──────────────────────────────────────────────────────────────────────
EMBED_TEXT_URL = os.environ.get("EMBED_TEXT_URL", "")          # e.g. http://127.0.0.1:8002/v1
EMBED_TEXT_MODEL = os.environ.get("EMBED_TEXT_MODEL", "qwen3-embedding-8b")
EMBED_IMAGE_URL = os.environ.get("EMBED_IMAGE_URL", "")        # CLIP-style endpoint
EMBED_API_KEY = os.environ.get("EMBED_API_KEY", "sk-local-embed")


def _embed_texts(texts: list) -> list:
    if not texts or not EMBED_TEXT_URL:
        return []
    try:
        from openai import OpenAI
        c = OpenAI(base_url=EMBED_TEXT_URL, api_key=EMBED_API_KEY, timeout=120.0)
        r = c.embeddings.create(model=EMBED_TEXT_MODEL, input=texts)
        return [d.embedding for d in r.data]
    except Exception:
        return []          # embedder not up yet — structural stub


def embed_text_4096(state: FrameworkState) -> dict:
    """4096-d text embeddings (Qwen3-Embedding-8B) of the transcript."""
    tr = state.get("transcript", "")
    texts = [tr] if tr and not tr.startswith("[00:00] …") else []
    vecs = _embed_texts(texts)
    return {"embeddings": {"text_4096": len(vecs) or len(texts), "dim": 4096}}


def embed_image_multimodal(state: FrameworkState) -> dict:
    """Multimodal (CLIP-style) image vectors for each captured frame."""
    frames = state.get("frames", []) or []
    return {"embeddings": {"image_vectors": len(frames)}}


def upsert_vectors_falkordb(state: FrameworkState) -> dict:
    """Upsert the text + image vectors into FalkorDB with a vector index."""
    emb = state.get("embeddings", {})
    return {"kg_nodes": [f"kg::vectors text={emb.get('text_4096', 0)} "
                         f"image={emb.get('image_vectors', 0)}"]}


def build_embed() -> StateGraph:
    g = StateGraph(FrameworkState)
    g.add_node("embed_text_4096", embed_text_4096)
    g.add_node("embed_image_multimodal", embed_image_multimodal)
    g.add_node("upsert_vectors_falkordb", upsert_vectors_falkordb)
    g.add_edge(START, "embed_text_4096")
    g.add_edge(START, "embed_image_multimodal")
    g.add_edge("embed_text_4096", "upsert_vectors_falkordb")
    g.add_edge("embed_image_multimodal", "upsert_vectors_falkordb")
    g.add_edge("upsert_vectors_falkordb", END)
    return g.compile()


# ──────────────────────────────────────────────────────────────────────
# ❸ requirements — Claude reads FalkorDB → data-eng + business reqs
# ──────────────────────────────────────────────────────────────────────
def retrieve_kg(state: FrameworkState) -> dict:
    """Claude retrieves grounded multimodal context from FalkorDB."""
    return {}


# Data-requirements search assesses each information item against the COBIT 5
# Information Quality Criteria taxonomy (ISACA, 2016, Figure 1): three categories
# — Intrinsic, Contextual, Security — totalling 15 criteria. The relevance rating
# (High/Medium/Low) per criterion is the figure's illustration and is enterprise-
# contextual (actual importance depends on the specific enterprise).
# https://www.isaca.org/resources/news-and-trends/industry-news/2016/using-cobit-5-enabling-information-to-perform-an-information-quality-assessment
#
# Each CRITERION is rendered as its own node (a leaf under its category subgraph)
# so the whole taxonomy is visible in the graph, mirroring the ISACA figure.
COBIT5 = {
    "intrinsic": [
        ("Accuracy", "High"), ("Objectivity", "High"),
        ("Believability", "Medium"), ("Reputation", "Medium"),
    ],
    "contextual": [
        ("Relevancy", "High"), ("Completeness", "High"), ("Currency", "Low"),
        ("Appropriate Amount", "High"), ("Concise Representation", "Medium"),
        ("Consistent Representation", "Low"), ("Interpretability", "High"),
        ("Understandability", "High"), ("Ease of Manipulation", "Low"),
    ],
    "security": [
        ("Availability", "Medium"), ("Restricted Access", "High"),
    ],
}


def _make_criterion_node(category: str, name: str, relevance: str):
    """One COBIT criterion = one leaf node. Presence in the graph is the visible
    evidence; it also records the assessment in state (idempotent, keyed)."""
    def criterion(state: FrameworkState) -> dict:
        return {"data_eng_requirements": {
            f"{category}:{name}": {"category": category, "relevance": relevance}}}
    return criterion


def _category_header(state: FrameworkState) -> dict:
    """Passthrough grouping node — the COBIT category that its criteria hang off."""
    return {}


def extract_business_requirements(state: FrameworkState) -> dict:
    """Claude → business requirements (outcomes, actors, constraints)."""
    return {"business_requirements": ["actors", "outcomes", "constraints"]}


# Display names for the three COBIT 5 categories (header nodes).
_COBIT_CATEGORIES = [("intrinsic", "Intrinsic"),
                     ("contextual", "Contextual"),
                     ("security", "Security")]


def build_requirements() -> StateGraph:
    """One subgraph, one level deep so Studio renders it whole:
        retrieve_kg ─┬─ COBIT: Intrinsic  ─→ {4 criterion nodes}
                     ├─ COBIT: Contextual ─→ {9 criterion nodes}
                     ├─ COBIT: Security   ─→ {2 criterion nodes}
                     └─ extract_business_requirements
    Every one of the 15 COBIT criteria is a visible, labelled node."""
    g = StateGraph(FrameworkState)
    g.add_node("retrieve_kg", retrieve_kg)
    g.add_edge(START, "retrieve_kg")

    for key, label in _COBIT_CATEGORIES:
        header = f"COBIT {label}"
        g.add_node(header, _category_header)
        g.add_edge("retrieve_kg", header)
        for name, relevance in COBIT5[key]:
            leaf = f"{name} ({relevance})"
            g.add_node(leaf, _make_criterion_node(key, name, relevance))
            g.add_edge(header, leaf)
            g.add_edge(leaf, END)

    g.add_node("extract_business_requirements", extract_business_requirements)
    g.add_edge("retrieve_kg", "extract_business_requirements")
    g.add_edge("extract_business_requirements", END)
    return g.compile()


# ──────────────────────────────────────────────────────────────────────
# ❹ data requirements — characterise the data behind the information reqs:
# the 5 V's (Volume, Velocity, Variety, Veracity, Value) plus data types,
# data sources, processing and consumers. Each check is its own node.
# ──────────────────────────────────────────────────────────────────────
DATA_REQUIREMENT_CHECKS = [
    ("Volume", "How much data — size, growth rate, retention horizon."),
    ("Velocity", "How fast — ingest throughput, batch vs streaming, latency."),
    ("Variety", "What forms — structured / semi / unstructured, formats, schemas."),
    ("Veracity", "How trustworthy — accuracy, completeness, noise, lineage."),
    ("Value", "Why it matters — the business value the data unlocks."),
    ("Data Types", "Concrete types/domains per field and entity."),
    ("Data Sources", "Systems of record, APIs, files and feeds it comes from."),
    ("Processing", "Transforms, enrichment, aggregation and quality gates applied."),
    ("Consumers", "Who/what consumes it — services, dashboards, models, users."),
]


def _data_check_evidence(state: FrameworkState) -> str:
    parts = []
    tr = state.get("transcript", "")
    if tr and not tr.startswith("[00:00] …"):
        parts.append("TRANSCRIPT:\n" + tr[:6000])
    caps, seen = [], set()
    for a in state.get("frame_analyses", []) or []:
        c = (a.get("caption") or "").strip()
        if c and c not in seen:
            seen.add(c)
            caps.append(c)
    if caps:
        parts.append("SCREEN:\n- " + "\n- ".join(caps[:20]))
    return "\n\n".join(parts)


def _llm_data_check(name: str, description: str, evidence: str) -> str:
    """Extract the actual value of one data-requirement dimension from the call."""
    if not evidence:
        return "not specified in call"
    try:
        from openai import OpenAI
        c = OpenAI(base_url=CANON_BASE_URL, api_key=VLM_API_KEY, timeout=120.0)
        prompt = (f"From the discovery-call evidence, state the actual '{name}' data "
                  f"requirement ({description}) for the system discussed — ONE concise, "
                  "specific sentence grounded in the evidence. If not determinable, "
                  "reply exactly 'not specified in call'.")
        r = c.chat.completions.create(
            model=CANON_MODEL, temperature=0, max_tokens=120,
            messages=[{"role": "user", "content": prompt + "\n\nEVIDENCE:\n" + evidence}])
        return r.choices[0].message.content.strip()
    except Exception as e:
        return f"(unavailable: {str(e)[:60]})"


def _make_data_check(name: str, description: str):
    """One data-requirement dimension = one node. Extracts the dimension's actual
    value from the call evidence (transcript + frames) and records it."""
    def check(state: FrameworkState) -> dict:
        finding = _llm_data_check(name, description, _data_check_evidence(state))
        return {"data_requirements": {name: {"checks_for": description, "finding": finding}}}
    return check


def build_data_requirements() -> StateGraph:
    """Fan out the nine data-requirement checks as sibling nodes."""
    g = StateGraph(FrameworkState)
    for name, desc in DATA_REQUIREMENT_CHECKS:
        g.add_node(name, _make_data_check(name, desc))
        g.add_edge(START, name)
        g.add_edge(name, END)
    return g.compile()


# ──────────────────────────────────────────────────────────────────────
# ❺ principles — the non-negotiables, one node per principle (subgraph)
# Each node institutes one principle and writes its definition + the gate
# criterion that downstream quality gates must enforce.
# ──────────────────────────────────────────────────────────────────────
def principle_modularity(state: FrameworkState) -> dict:
    return {"engineering_principles": {"modularity": {
        "definition": "Every information flow is its own LangGraph; nodes are "
                      "single-responsibility and independently testable.",
        "gate_criterion": "no node spans two flows; each node unit-testable in isolation",
    }}}


def principle_security(state: FrameworkState) -> dict:
    return {"engineering_principles": {"security": {
        "definition": "Per-tenant isolation, secrets via env, least-privilege "
                      "service access, no cross-tenant data bleed.",
        "gate_criterion": "tenant-scoped queries only; no hardcoded creds; isolation asserted",
    }}}


def principle_idempotency(state: FrameworkState) -> dict:
    return {"engineering_principles": {"idempotency": {
        "definition": "Every node re-runnable with the same input yields the same "
                      "output; upserts not inserts; resumable from any step.",
        "gate_criterion": "re-run == no-op; MERGE semantics; checkpointable",
    }}}


def principle_scalability(state: FrameworkState) -> dict:
    return {"engineering_principles": {"scalability": {
        "definition": "Designed for 10k; stateless nodes; fan-out over flows; "
                      "bounded per-run cost.",
        "gate_criterion": "stateless nodes; horizontal fan-out; cost/latency bounded",
    }}}


def build_principles() -> StateGraph:
    """Fan the four principles out in parallel — they're independent, and as
    separate nodes they're each visible/clickable in Studio."""
    g = StateGraph(FrameworkState)
    g.add_node("modularity", principle_modularity)
    g.add_node("security", principle_security)
    g.add_node("idempotency", principle_idempotency)
    g.add_node("scalability", principle_scalability)
    for p in ("modularity", "security", "idempotency", "scalability"):
        g.add_edge(START, p)
        g.add_edge(p, END)
    return g.compile()


# ──────────────────────────────────────────────────────────────────────
# ❺ flows — Claude identifies business flows → information flows
# ──────────────────────────────────────────────────────────────────────
def identify_business_flows(state: FrameworkState) -> dict:
    """Claude → business flows from the requirements."""
    return {"business_flows": ["onboarding", "billing", "support"]}


def derive_information_flows(state: FrameworkState) -> dict:
    """Claude → information flows (the units that each get a LangGraph)."""
    return {"information_flows": ["onboarding", "billing", "support"]}


def build_flows() -> StateGraph:
    g = StateGraph(FrameworkState)
    g.add_node("identify_business_flows", identify_business_flows)
    g.add_node("derive_information_flows", derive_information_flows)
    g.add_edge(START, "identify_business_flows")
    g.add_edge("identify_business_flows", "derive_information_flows")
    g.add_edge("derive_information_flows", END)
    return g.compile()


# ──────────────────────────────────────────────────────────────────────
# ❻ generate — Claude authors one LangGraph per information flow (fan-out)
# ──────────────────────────────────────────────────────────────────────
def dispatch_flows(state: FrameworkState) -> dict:
    """Fan-out point: one author branch per information flow."""
    return {}


def fan_out_flows(state: FrameworkState):
    flows = state.get("information_flows") or ["flow_A", "flow_B", "flow_C"]
    return [Send("author_langgraph", {"_active_flow": f}) for f in flows]


def author_langgraph(state: FrameworkState) -> dict:
    """Claude authors a LangGraph spec for one information flow."""
    flow = state.get("_active_flow", "flow")
    return {"generated_langgraphs": [f"langgraph::{flow}"]}


def build_generate() -> StateGraph:
    g = StateGraph(FrameworkState)
    g.add_node("dispatch_flows", dispatch_flows)
    g.add_node("author_langgraph", author_langgraph)
    g.add_edge(START, "dispatch_flows")
    g.add_conditional_edges("dispatch_flows", fan_out_flows, ["author_langgraph"])
    g.add_edge("author_langgraph", END)        # fan-in via the `add` reducer
    return g.compile()


# ──────────────────────────────────────────────────────────────────────
# ❼ gates — Qwen 27B builds quality gates → Claude verifies (refine loop)
# ──────────────────────────────────────────────────────────────────────
def claude_spec_gates(state: FrameworkState) -> dict:
    """Claude specs the quality gates from the engineering principles."""
    return {}


def qwen_build_gates(state: FrameworkState) -> dict:
    """Qwen3.6 27B builds the quality-gate implementations."""
    return {"quality_gates": ["modularity_gate", "security_gate",
                              "idempotency_gate", "scalability_gate"]}


def claude_verify(state: FrameworkState) -> dict:
    """Claude verifies gate outputs against principles; loops if insufficient."""
    n = state.get("refine_count", 0)
    return {"verification": {"passed": n >= 1}, "refine_count": n + 1}


def verify_gate(state: FrameworkState) -> str:
    return "pass" if state.get("verification", {}).get("passed") else "refine"


def build_gates() -> StateGraph:
    g = StateGraph(FrameworkState)
    g.add_node("claude_spec_gates", claude_spec_gates)
    g.add_node("qwen_build_gates", qwen_build_gates)
    g.add_node("claude_verify", claude_verify)
    g.add_edge(START, "claude_spec_gates")
    g.add_edge("claude_spec_gates", "qwen_build_gates")
    g.add_edge("qwen_build_gates", "claude_verify")
    g.add_conditional_edges("claude_verify", verify_gate,
                            {"pass": END, "refine": "qwen_build_gates"})
    return g.compile()


# ──────────────────────────────────────────────────────────────────────
# ❾ assemble canonical model — take ALL extracted evidence and reconstruct the
# information supply chain (value chain) as ONE canonical, technical model in
# FalkorDB. This is the assembly the whole extraction pipeline feeds: parts in,
# canonical model out.
# ──────────────────────────────────────────────────────────────────────
# Canonical technical vocabulary the evidence is normalised into.
CANONICAL_ENTITY_TYPES = ["DataSource", "Dataset", "Transformation",
                          "InformationProduct", "Consumer", "Control",
                          "Actor", "System"]
# The information supply chain (value chain) stages entities are linked across.
SUPPLY_CHAIN_STAGES = ["Source", "Acquire", "Transform", "Store", "Serve",
                       "Consume"]


# The assembly reasons with the local model that's loaded (defaults to the VLM
# endpoint, which also serves text). Point CANON_BASE_URL/CANON_MODEL at the
# coder instead when it's the one resident.
CANON_BASE_URL = os.environ.get("CANON_BASE_URL", VLM_BASE_URL)
CANON_MODEL = os.environ.get("CANON_MODEL", VLM_MODEL)
CANON_PROMPT = (
    "You are a data architect. From the discovery-call EVIDENCE below, "
    "reconstruct the information supply chain as a CANONICAL model: the real "
    "entities and how data flows between them. Return STRICT JSON only:\n"
    '{"entities": {"DataSource": [{"name": "", "evidence": ""}], "Dataset": [], '
    '"Transformation": [], "InformationProduct": [], "Consumer": [], '
    '"Control": [], "Actor": [], "System": []}, '
    '"flows": [{"from": "<name>", "from_type": "<entity type>", '
    '"to": "<name>", "to_type": "<entity type>", "data": "<what flows>"}], '
    '"value_stream": {"trigger": "<triggering need>", "value": "<value delivered>", '
    '"steps": ["<operational step>"], '
    '"systems": [{"name": "<system>", "steps": [0]}]}}\n'
    "Use only entities grounded in the evidence; empty lists where none. Order "
    "flows and value-stream steps from origin/need to final consumer/value.")


def _llm_extract_model(evidence: str) -> dict:
    from openai import OpenAI
    client = OpenAI(base_url=CANON_BASE_URL, api_key=VLM_API_KEY, timeout=180.0)
    resp = client.chat.completions.create(
        model=CANON_MODEL, temperature=0, max_tokens=1800,
        messages=[{"role": "user",
                   "content": CANON_PROMPT + "\n\nEVIDENCE:\n" + evidence}])
    return _parse_vlm(resp.choices[0].message.content)


def gather_evidence(state: FrameworkState) -> dict:
    """Bundle the real extracted evidence — transcript + distinct frame captions,
    UI actions and any sensitive items — as the input to assembly."""
    parts, seen = [], set()
    tr = state.get("transcript", "")
    if tr and not tr.startswith("[00:00] …"):
        parts.append("TRANSCRIPT:\n" + tr[:12000])
    caps, actions, secrets = [], [], []
    for a in state.get("frame_analyses", []) or []:
        c = (a.get("caption") or "").strip()
        if c and c not in seen:
            seen.add(c)
            caps.append(c)
        act = ((a.get("ui") or {}).get("action") or "").strip()
        if act and act not in seen:
            seen.add(act)
            actions.append(act)
        for s in a.get("sensitive") or []:
            secrets.append(f"{s.get('type')}={s.get('value')}")
    if caps:
        parts.append("SCREEN CAPTIONS (distinct):\n- " + "\n- ".join(caps[:40]))
    if actions:
        parts.append("UI ACTIONS (distinct):\n- " + "\n- ".join(actions[:40]))
    if secrets:
        parts.append("SENSITIVE SHOWN:\n- " + "\n- ".join(secrets[:40]))
    # Web-scan findings become evidence too, so the canonical assembly maps the
    # discovered APIs / cloud / data services / databases onto canonical entity
    # types (System / DataSource / Dataset / Transformation / Control) and into
    # the supply chain — the scan feeds the deliverable, it is not a dead-end.
    wf = state.get("web_findings") or {}
    web_lines = []
    for cat in ("apis", "cloud_providers", "data_services", "databases"):
        for f in (wf.get(cat) or [])[:20]:
            web_lines.append(f"[{cat}] {f.get('name')} — {f.get('evidence')} "
                             f"({f.get('source')})")
    if web_lines:
        parts.append("WEBSITE TECHNICAL SURFACE (scanned):\n- " + "\n- ".join(web_lines))
    # Job postings are dense technical evidence: roles being hired, the tech stack
    # named in the JDs, and each position's mission — all feed the canonical model.
    jf = state.get("job_findings") or {}
    job_lines = []
    for r in (jf.get("roles") or [])[:15]:
        job_lines.append(f"[role] {r.get('role')} — {r.get('evidence')}")
    for t in (jf.get("tech_stack") or [])[:30]:
        job_lines.append(f"[stack:{t.get('category')}] {t.get('tech')} — \"{t.get('evidence')}\"")
    for m in (jf.get("missions") or [])[:8]:
        job_lines.append(f"[mission] {m.get('role')}: {m.get('evidence')}")
    if job_lines:
        parts.append("HIRING / JOB-POSTING SIGNAL:\n- " + "\n- ".join(job_lines))
    # Corporate graph: ownership + subsidiaries (each a related data universe) +
    # M&A events — integration/migration/consolidation requirement signal.
    cf = state.get("corporate_findings") or {}
    corp_lines = []
    for o in (cf.get("ownership") or [])[:6]:
        corp_lines.append(f"[{o.get('relation')}] {o.get('entity')} — {o.get('evidence')}")
    for s in (cf.get("subsidiaries") or [])[:15]:
        corp_lines.append(f"[subsidiary] {s.get('entity')} — {s.get('evidence')}")
    for m in (cf.get("ma_events") or [])[:10]:
        corp_lines.append(f"[{m.get('relation')}] {m.get('evidence')}")
    if corp_lines:
        parts.append("CORPORATE GRAPH / M&A:\n- " + "\n- ".join(corp_lines))
    return {"evidence_bundle": ("\n\n".join(parts) or "(no evidence)")[:16000]}


def resolve_canonical_entities(state: FrameworkState) -> dict:
    """LLM-normalise the evidence into canonical technical entities (DataSource /
    Dataset / Transformation / InformationProduct / Consumer / Control / Actor /
    System) and the raw flows between them."""
    bundle = state.get("evidence_bundle", "")
    if not bundle or bundle == "(no evidence)":
        return {"canonical_entities": {t: [] for t in CANONICAL_ENTITY_TYPES}}
    # Synthesis needs the model service. If it's down/unreachable, degrade
    # HONESTLY — empty canonical model + a recorded reason — rather than crashing
    # the whole run. We never fabricate entities to fill the gap.
    try:
        parsed = _llm_extract_model(bundle)
    except Exception as e:
        return {"canonical_entities": {t: [] for t in CANONICAL_ENTITY_TYPES},
                "canonical_model": {"synthesis_skipped": f"model service unavailable: "
                                    f"{type(e).__name__}: {str(e)[:120]}"}}
    ents = parsed.get("entities") or {}
    ents = {t: (ents.get(t) or []) for t in CANONICAL_ENTITY_TYPES}
    return {"canonical_entities": ents, "supply_chain": parsed.get("flows") or [],
            "value_stream": parsed.get("value_stream") or {}}


def assemble_supply_chain(state: FrameworkState) -> dict:
    """Link entities into the information supply chain (value chain) — dedupe the
    extracted flows into ordered Source → … → Consumer edges."""
    out, seen = [], set()
    for f in state.get("supply_chain", []) or []:
        k = (f.get("from"), f.get("to"), f.get("data"))
        if k not in seen and f.get("from") and f.get("to"):
            seen.add(k)
            out.append(f)
    return {"supply_chain": out}


def validate_completeness(state: FrameworkState) -> dict:
    """Engineering check: flag orphan parts — entities never appearing in a flow,
    and flows whose endpoints aren't resolved entities."""
    flows = state.get("supply_chain", []) or []
    names = {n for f in flows for n in (f.get("from"), f.get("to")) if n}
    ents = state.get("canonical_entities", {}) or {}
    all_ent_names = {i.get("name") if isinstance(i, dict) else str(i)
                     for lst in ents.values() for i in (lst or [])}
    orphans = sorted(n for n in all_ent_names if n and n not in names)
    return {"canonical_model": {"orphans": orphans, "flow_count": len(flows)}}


def emit_canonical_model(state: FrameworkState) -> dict:
    """Materialise the assembled canonical model into FalkorDB as the unified
    information supply chain."""
    return {"canonical_model": {
        "entities": state.get("canonical_entities", {}),
        "chain": state.get("supply_chain", []),
        "store": "falkordb::canonical_model",
    }}


def emit_ontology_diagram(state: FrameworkState) -> dict:
    """Output 1 — data ontology diagram (canonical entities + relationships)."""
    from canonical_render import render_ontology
    return {"diagrams": {"ontology": render_ontology(state.get("canonical_model"))}}


def emit_dataflow_diagram(state: FrameworkState) -> dict:
    """Output 2 — data flow diagram (the information supply chain, DFD notation)."""
    from canonical_render import render_dataflow
    return {"diagrams": {"dataflow": render_dataflow(state.get("canonical_model"))}}


def emit_value_stream_diagram(state: FrameworkState) -> dict:
    """Output 3 — SAFe Development Value Stream (trigger → steps → value + systems)."""
    from canonical_render import render_value_stream
    return {"diagrams": {"value_stream": render_value_stream(state.get("value_stream"))}}


def build_canonical_model() -> StateGraph:
    g = StateGraph(FrameworkState)
    g.add_node("gather_evidence", gather_evidence)
    g.add_node("resolve_canonical_entities", resolve_canonical_entities)
    g.add_node("assemble_supply_chain", assemble_supply_chain)
    g.add_node("validate_completeness", validate_completeness)
    g.add_node("emit_canonical_model", emit_canonical_model)
    g.add_node("emit_ontology_diagram", emit_ontology_diagram)        # output 1
    g.add_node("emit_dataflow_diagram", emit_dataflow_diagram)        # output 2
    g.add_node("emit_value_stream_diagram", emit_value_stream_diagram)  # output 3
    g.add_edge(START, "gather_evidence")
    g.add_edge("gather_evidence", "resolve_canonical_entities")
    g.add_edge("resolve_canonical_entities", "assemble_supply_chain")
    g.add_edge("assemble_supply_chain", "validate_completeness")
    g.add_edge("validate_completeness", "emit_canonical_model")
    g.add_edge("emit_canonical_model", "emit_ontology_diagram")       # three diagram outputs
    g.add_edge("emit_canonical_model", "emit_dataflow_diagram")
    g.add_edge("emit_canonical_model", "emit_value_stream_diagram")
    g.add_edge("emit_ontology_diagram", END)
    g.add_edge("emit_dataflow_diagram", END)
    g.add_edge("emit_value_stream_diagram", END)
    return g.compile()


# ──────────────────────────────────────────────────────────────────────
# ❿ dossier — compile the final DIKW deliverable PDF (all artifacts + LLM
# diagram descriptions). The end result, produced IN the graph.
# ──────────────────────────────────────────────────────────────────────
def describe_diagrams(state: FrameworkState) -> dict:
    """LLM (VLM) descriptions of each generated diagram."""
    import os as _os
    import build_dossier as bd
    D = bd.DIAG
    return {"diagram_descriptions": {
        "dfd": bd.describe(_os.path.join(D, "data_flow_diagram.png"), "data-flow diagram"),
        "onto": bd.describe(_os.path.join(D, "data_ontology.png"), "data ontology diagram"),
        "vs": bd.describe(_os.path.join(D, "value_stream_sportsbook.png"),
                          "SAFe development value stream"),
    }}


def compile_pdf(state: FrameworkState) -> dict:
    """Assemble the DIKW dossier PDF from artifacts + descriptions."""
    import build_dossier as bd
    return {"dossier": bd.build(state.get("diagram_descriptions"))}


def build_dossier_stage() -> StateGraph:
    g = StateGraph(FrameworkState)
    g.add_node("describe_diagrams", describe_diagrams)
    g.add_node("compile_pdf", compile_pdf)
    g.add_edge(START, "describe_diagrams")
    g.add_edge("describe_diagrams", "compile_pdf")
    g.add_edge("compile_pdf", END)
    return g.compile()


# ──────────────────────────────────────────────────────────────────────
# ⓫ chat — stand up the web "talk to the requirements" UI. Final stage; the
# chat window is the very last thing the pipeline produces.
# ──────────────────────────────────────────────────────────────────────
CHAT_PORT = os.environ.get("CHAT_PORT", "8095")
CHAT_HOST = os.environ.get("CHAT_HOST", "deathstar")


def assemble_chat_context(state: FrameworkState) -> dict:
    """Write the grounding knowledge the chat UI answers from."""
    import json as _json
    kb = {
        "data_requirements": state.get("data_requirements")
        or [n for n, _ in DATA_REQUIREMENT_CHECKS],
        "information_quality_cobit5": {k: [n for n, _ in v] for k, v in COBIT5.items()},
        "engineering_principles": ["modularity", "security", "idempotency", "scalability"],
        "canonical_entities": state.get("canonical_entities") or {},
        "value_stream": state.get("value_stream") or {},
        "supply_chain": state.get("supply_chain") or [],
        "web_findings": state.get("web_findings") or {},
        "job_findings": state.get("job_findings") or {},
        "corporate_findings": state.get("corporate_findings") or {},
        "transcript_excerpt": (state.get("transcript") or "")[:3500],
    }
    path = os.path.join(os.path.dirname(__file__), "video_test", "chat_context.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _json.dump(kb, open(path, "w"))
    return {}


def serve_chat_ui(state: FrameworkState) -> dict:
    """Launch the chat server if it isn't already up (idempotent), return URL."""
    import subprocess
    import sys
    import urllib.request
    url = f"http://{CHAT_HOST}:{CHAT_PORT}/"
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{CHAT_PORT}/health", timeout=2)
        return {"chat_url": url}            # already serving
    except Exception:
        pass
    env = {**os.environ, "CHAT_PORT": str(CHAT_PORT),
           "CHAT_BASE_URL": VLM_BASE_URL, "CHAT_MODEL": VLM_MODEL}
    log = open("/tmp/chat-app.log", "a")
    subprocess.Popen([sys.executable, os.path.join(os.path.dirname(__file__), "chat_app.py")],
                     env=env, stdout=log, stderr=log, start_new_session=True)
    return {"chat_url": url}


def build_chat_stage() -> StateGraph:
    g = StateGraph(FrameworkState)
    g.add_node("assemble_chat_context", assemble_chat_context)
    g.add_node("serve_chat_ui", serve_chat_ui)
    g.add_edge(START, "assemble_chat_context")
    g.add_edge("assemble_chat_context", "serve_chat_ui")
    g.add_edge("serve_chat_ui", END)
    return g.compile()


# ──────────────────────────────────────────────────────────────────────
# (legacy) persist — store generated LangGraphs in FalkorDB
# ──────────────────────────────────────────────────────────────────────
def persist_langgraphs(state: FrameworkState) -> dict:
    """Store the generated LangGraphs in FalkorDB as structured knowledge."""
    return {"stored_refs": ["falkordb::langgraph_registry"]}


# ──────────────────────────────────────────────────────────────────────
# Top-level framework graph — phases as expandable subgraphs
# ──────────────────────────────────────────────────────────────────────
# Ordered pipeline phases (name, subgraph builder). Shared by the compiled graph
# and the swap-aware run-orchestrator (orchestrate.py).
PHASES = [
    ("capture", build_capture),
    ("web scan", build_web_scan),
    ("job scan", build_job_scan),
    ("corporate scan", build_corporate_scan),
    ("embed", build_embed),
    ("analyse frames", build_analyse_frames),
    ("principles", build_principles),
    ("information requirements", build_requirements),
    ("data requirements", build_data_requirements),
    ("flows", build_flows),
    ("generate", build_generate),
    ("gates", build_gates),
    ("assemble canonical model", build_canonical_model),
    ("dossier", build_dossier_stage),
    ("chat", build_chat_stage),
]


def build_framework_graph():
    g = StateGraph(FrameworkState)
    # Each stage is immediately followed by a top-level 'persist … to FalkorDB'
    # node, so persistence is visible in the main flow.
    prev = START
    for name, builder in PHASES:
        sub = builder()
        persist = f"persist {name} to FalkorDB"
        g.add_node(name, sub)
        g.add_node(persist, _persist_stage(name))
        g.add_edge(prev, name)
        g.add_edge(name, persist)
        prev = persist
    g.add_edge(prev, END)
    return g.compile()


graph = build_framework_graph()
