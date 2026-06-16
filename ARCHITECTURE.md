# dev-framework — Low-Level Architecture

> A LangGraph pipeline that turns a **discovery-call recording** into structured
> engineering knowledge: a reconstructed information value chain, a DIKW dossier
> PDF, and an interactive "talk to the requirements" chat.
>
> This document is the engineering reference. It describes the runtime topology,
> the state contract, every phase's nodes/edges/reducers, the GPU execution
> model, the data schemas exchanged with the models, and the known divergences
> between the current code and the one validated run on disk. Audience: engineers
> who will run, debug, or extend the graph.

---

## 1. Design axioms

These are load-bearing — every structural decision below follows from them.

1. **The graph is the deliverable.** All product logic lives in graph nodes.
   `orchestrate.py`, `*.sh`, and the render/dossier/chat modules are *harness*,
   not product path — they are invoked *from* nodes or wrap the graph's
   execution. There are no side scripts that mutate product state out-of-band.
2. **Everything accretes into one state object.** `FrameworkState` is a single
   `TypedDict` that flows through all 12 phases. Each phase reads what earlier
   phases wrote and contributes its own slice. Reducers (§3) govern how
   concurrent writes merge.
3. **Each phase is a *subgraph*.** Phases are compiled `StateGraph`s mounted as
   nodes in the top-level graph, so LangGraph Studio renders the whole pipeline
   with double-click drill-down, and each phase is independently testable.
4. **Visible structure over hidden logic.** Where a taxonomy drives behaviour
   (the 15 COBIT-5 criteria, the 11 sensitive-data types, the 7 UI fields, the
   9 data-requirement dimensions, the 4 principles), each element is rendered as
   its own node. The graph *shows what it looks for*; the heavy node does the
   work.
5. **One GPU, one model at a time.** A single 24 GB RTX 4090. Models are
   swapped per phase by `model.sh` — never co-resident. The graph cannot swap
   GPU models mid-run, so the swap orchestration lives in `orchestrate.py`.
6. **Idempotent persistence.** Every phase is followed by a `persist … to
   FalkorDB` node keyed by stage name (upsert semantics, re-run == no-op).

---

## 2. Runtime topology

### 2.1 Process / service layout

```
┌──────────────────────────────────────────────────────────────────────┐
│ host: deathstar                                                        │
│                                                                        │
│  orchestrate.py  ──drives──▶  framework_graph.graph (LangGraph)        │
│       │                              │                                  │
│       │ per-phase swap               │ node bodies call ▼               │
│       ▼                              │                                  │
│  model.sh ──┐                        │                                  │
│             ├─ serve_vlm.sh   ▶ vLLM :8001  Qwen2.5-VL-7B-AWQ          │
│             ├─ serve_embed.sh ▶ vLLM :8002  Qwen3-Embedding-8B (4096d) │
│             └─ coder          ▶ vLLM :8000  Qwen3-Coder-30B (optional) │
│                                                                        │
│  faster-whisper (CPU, in-process)   ── ASR transcript                  │
│  ffmpeg (subprocess)                ── frame + audio extraction        │
│  FalkorDB                           ── vectors + canonical model       │
│  chat_app.py (subprocess)           ▶ :8095  talk-to-requirements UI   │
│  build_viewer.py output             ▶ static viewer.html (pan/zoom SVG)│
└──────────────────────────────────────────────────────────────────────┘
```

Only **one** of the three vLLM endpoints is alive at any moment — `model.sh`
kills whatever compute process owns the card before starting the next server
and blocks until `/v1/models` answers.

### 2.2 Port / endpoint map

| Port | Server | Served model name | Used by |
|------|--------|-------------------|---------|
| 8001 | `serve_vlm.sh` | `qwen2.5-vl-7b` | analyse frames, data-requirements LLM, canonical assembly, dossier descriptions, chat |
| 8002 | `serve_embed.sh` | `qwen3-embedding-8b` | embed stage (text 4096-d) |
| 8000 | coder (`local-llm-server/serve.sh`) | (coder) | optional heavier reasoning — point `CANON_BASE_URL`/`CANON_MODEL` here |
| 8095 | `chat_app.py` | — | the chat UI launched by the `chat` phase |

All model traffic is OpenAI-compatible (`openai` client against
`http://127.0.0.1:<port>/v1`).

---

## 3. The state contract — `FrameworkState`

A single `TypedDict(total=False)`. Each field carries an `Annotated[..., reducer]`
so concurrent (fan-out / parallel-terminal) writes merge deterministically
instead of raising `InvalidUpdateError`.

### 3.1 Reducers

| Reducer | Semantics | Why it exists |
|---------|-----------|---------------|
| `_keep(a,b)` | keep-last; `b if b is not None else a` | A subgraph with parallel paths to its `END` emits its pass-through channels once **per branch**. For identical pass-through writes this collapses the duplicates instead of erroring. |
| `_merge(a,b)` | shallow dict merge `{**a, **b}` | Lets N parallel nodes each write *their slice* of a dict channel (e.g. the 4 principle nodes, the 15 COBIT nodes, the 9 data-check nodes) without clobbering siblings. |
| `add` (operator) | list concatenation | Fan-in for `generated_langgraphs`: one item appended per `Send` branch. |

> **Rule when adding state:** if a channel can be written by more than one node
> in the same super-step (parallel branches, `Send` fan-out, or a subgraph whose
> internal branches both reach `END`), it **must** use `_merge`/`add`/`_keep`.
> A plain channel written twice in one step throws.

### 3.2 Channels (grouped by producing phase)

| Channel | Reducer | Producer(s) | Meaning |
|---------|---------|-------------|---------|
| `recording` | `_keep` | capture | source video path |
| `url` | `_keep` | capture | website to scan (optional, additive peer input) |
| `frames` | `_keep` | capture | ffmpeg frame file paths |
| `transcript` | `_keep` | capture | ASR full text |
| `web_observations` | `_keep` | web scan | raw crawl: pages/headers/dns/tls/assets/probes |
| `web_findings` | `_merge` | web scan | `{apis, cloud_providers, data_services, databases}` (4 detectors) |
| `scan_features` | `_merge` | web scan | which web-scan detectors fired (visible ✓) |
| `company` | `_keep` | (input/derived) | company name for job-board lookup (optional) |
| `job_postings` | `_keep` | job scan | raw job-board result: postings + block state |
| `job_findings` | `_merge` | job scan | `{roles, tech_stack, missions}` (3 detectors) |
| `job_features` | `_merge` | job scan | which job-scan detectors fired (visible ✓) |
| `frame_analyses` | `_keep` | analyse frames | per-frame VLM records (list) |
| `frame_features` | `_merge` | analyse frames | which extraction features fired (visual) |
| `kg_nodes` | `_keep` | embed | FalkorDB vector node refs |
| `embeddings` | `_merge` | embed | `{text_4096, dim, image_vectors}` |
| `data_eng_requirements` | `_merge` | information requirements | COBIT-5 assessment, keyed `cat:Name` |
| `data_requirements` | `_merge` | data requirements | 9 dimensions → `{checks_for, finding}` |
| `business_requirements` | `_keep` | information requirements | **stub** → `["actors","outcomes","constraints"]` |
| `engineering_principles` | `_merge` | principles | 4 principles → `{definition, gate_criterion}` |
| `business_flows` | `_keep` | flows | **stub** |
| `information_flows` | `_keep` | flows | **stub** — units that each get a LangGraph |
| `generated_langgraphs` | `add` | generate | one ref per information flow (fan-in) |
| `quality_gates` | `_keep` | gates | **stub** Qwen-built gates |
| `verification` | `_keep` | gates | Claude verdict `{passed}` |
| `refine_count` | `_keep` | gates | bounds the verify→rebuild loop |
| `stored_refs` | `_keep` | (legacy persist) | FalkorDB registry refs |
| `persisted` | `_merge` | every phase | `{stage: "falkordb::stage/<stage>"}` |
| `canonical_entities` | `_keep` | assemble | 8 entity types → instances |
| `supply_chain` | `_keep` | assemble | deduped information-flow edges |
| `evidence_bundle` | `_keep` | assemble | gathered evidence text |
| `value_stream` | `_keep` | assemble | SAFe value-stream model |
| `canonical_model` | `_merge` | assemble | unified model written to FalkorDB |
| `diagrams` | `_merge` | assemble | rendered output paths |
| `diagram_descriptions` | `_keep` | dossier | VLM descriptions of each diagram |
| `dossier` | `_keep` | dossier | PDF path |
| `chat_url` | `_keep` | chat | URL of launched UI |
| `_active_flow` | `_keep` | generate | fan-out scratch (current flow) |

---

## 4. Top-level assembly

`build_framework_graph()` builds the master graph from the ordered `PHASES`
list. For each `(name, builder)`:

```python
sub     = builder()                       # compiled subgraph
persist = f"persist {name} to FalkorDB"   # per-stage upsert node
g.add_node(name, sub)
g.add_node(persist, _persist_stage(name))
g.add_edge(prev, name)
g.add_edge(name, persist)
prev = persist                            # strictly linear backbone
```

So the backbone is strictly sequential:

```
START → capture → persist capture → embed → persist embed → analyse frames
      → persist analyse frames → principles → … → chat → persist chat → END
```

`PHASES` (the single source of truth, shared with `orchestrate.py` and
`build_viewer.py`):

| # | Phase name | Builder | Real / Stub | GPU model (orchestrate) |
|---|------------|---------|-------------|--------------------------|
| 1 | capture | `build_capture` | real (ffmpeg + whisper) | — (CPU) |
| 2 | web scan | `build_web_scan` | real (headless-Chromium DOM render + runtime API capture + signature detection) | — (network/CPU) |
| 3 | job scan | `build_job_scan` | real (Indeed search via headless Chromium; roles/mission live, full-JD tech limited by Indeed blocking; pluggable backend) | — (network/CPU) |
| 4 | embed | `build_embed` | real-ready (no-op if embedder down) | embed |
| 5 | analyse frames | `build_analyse_frames` | real (VLM) | vlm |
| 6 | principles | `build_principles` | real (static knowledge) | — |
| 7 | information requirements | `build_requirements` | COBIT real / business-reqs stub | — |
| 8 | data requirements | `build_data_requirements` | real (VLM) | vlm |
| 9 | flows | `build_flows` | **stub** | — |
| 10 | generate | `build_generate` | **stub** (fan-out shape real) | — |
| 11 | gates | `build_gates` | **stub** (refine loop real) | — |
| 12 | assemble canonical model | `build_canonical_model` | real (VLM) | vlm |
| 13 | dossier | `build_dossier_stage` | real (VLM + reportlab) | vlm |
| 14 | chat | `build_chat_stage` | real (subprocess) | vlm |

`graph = build_framework_graph()` is the module-level export referenced by
`langgraph.json` (`./framework_graph.py:graph`).

---

## 5. Phase-by-phase low-level detail

Notation: nodes in `code`, edges with `→`, parallel branches stacked.

### 5.1 capture — `build_capture`

```
START → ingest_recording → extract_frames    → END
                         └→ extract_transcript → END   (parallel)
```

- **`ingest_recording`** — sets `recording` (defaults to `discovery_call.mp4`).
- **`extract_frames`** — ffmpeg `fps=FRAME_FPS` (default 1), `-qscale:v 3`,
  optional `-frames:v FRAME_LIMIT` (0 = all = 100%). Writes
  `video_test/graph_frames/f_%05d.jpg`, clears stale jpgs first. **Falls back**
  to placeholder frame ids when `recording` is not a real file → keeps the
  representational graph runnable with no video.
- **`extract_transcript`** — ffmpeg downmixes to 16 kHz mono WAV, then
  faster-whisper (`WHISPER_MODEL=small`, `device=cpu`, `compute=int8`,
  `vad_filter=True`). Writes `<stem>_transcript.txt` (`[mm:ss] text`) and
  `<stem>_transcript.jsonl` (`{start,end,text}`). Returns joined text in
  `transcript`. CPU-only **by design** — the GPU is held by the VLM.

Env: `FRAME_FPS`, `FRAME_LIMIT`, `FRAMES_DIR`, `WHISPER_MODEL`,
`WHISPER_DEVICE`, `WHISPER_COMPUTE`, `TRANSCRIPT_DIR`.

> **Import-time gotcha:** `FRAME_FPS`/`FRAME_LIMIT` are read at module import.
> `orchestrate.py` sets them in `os.environ` *before* `from framework_graph
> import PHASES`. Any other entrypoint must do the same or the defaults apply.

> `ingest_recording` was renamed `ingest_sources`: it now takes the **additive,
> each-optional** inputs `recording` and/or `url`, and SSRF-validates the URL
> (an unsafe/empty URL is dropped to `""`, not fetched).

### 5.1b web scan — `build_web_scan`

```
START → crawl_site ─┬→ detect APIs            → END
                    ├→ detect cloud providers → END
                    ├→ detect data services   → END
                    └→ detect databases       → END
```

A peer **input** phase (right after capture, before embed): given a `url`, it
collects the site's technical surface as grounded evidence. No GPU — `urllib`
crawl + signature detection on CPU/network. Logic lives in `web_scan.py`
(harness, called from the nodes).

- **`crawl_site`** — the one heavy node. Calls `web_scan.crawl(url)`: a
  **bounded, same-origin, SSRF-guarded** BFS that **renders each page in headless
  Chromium (Playwright), executes its JavaScript, and captures every network
  request the page actually makes** — this is how APIs are discovered (HARD RULE:
  from the rendered DOM, not static HTML). Runtime XHR/fetch/websocket/JSON
  responses become `network_apis`; their hosts also feed the cloud/data/db
  detectors. As a supplement it regex-scans the rendered DOM and same-origin JS
  bundles for statically-referenced endpoints, and does urllib site-level probes
  (DNS/CNAME, TLS issuer, robots, sitemap, `/openapi.json`, `/graphql`, …).
  Config: `SCAN_MAX_PAGES`=25, `SCAN_MAX_DEPTH`=2, `SCAN_NAV_TIMEOUT_MS`=20000,
  `SCAN_SETTLE_MS`=2500, `SCAN_JS`=1, `SCAN_IGNORE_HTTPS_ERRORS` (set when the
  egress path MITMs TLS with an untrusted CA). **Falls back** to an empty (well-
  formed) observations dict when no `url`; if Playwright/Chromium is unavailable
  it records the failure LOUDLY (`dom_rendered=False` + errors) rather than
  silently degrading to static-only — API discovery requires the browser.
- **Four detector nodes** (the reified taxonomy, Axiom IV) each extract their
  category from the observations into `web_findings[<key>]` (the `_merge`
  channel) and a ✓ into `scan_features`:
  - `detect_apis` — **primary:** the runtime `network_apis` captured from the
    rendered DOM (XHR/fetch/websocket/JSON), grouped by method + host+path.
    **Supplements:** OpenAPI/Swagger/GraphQL/OIDC probes (only when the response
    **actually looks like JSON** — a 200 text/html SPA catch-all is *not* an
    API), inline `/api`/`/graphql`/`wp-json`/`admin-ajax` references from DOM+JS,
    and `Link`/`Allow` header API surfaces (collapsed by API target across pages).
  - `detect_cloud_providers` — header sigs (`x-amz-*`, `cf-ray`, `x-served-by`,
    `x-vercel-id`, …), asset-host / CNAME sigs (`*.cloudfront.net`,
    `*.azureedge.net`, …), and TLS issuer org.
  - `detect_data_services` — managed-SaaS sigs in asset hosts / inline endpoints
    (Firebase, Supabase, Algolia, Segment, Snowflake, GTM, Sentry, Stripe, …).
  - `detect_databases` — DBaaS host sigs (Firestore, Mongo Atlas, RDS, Neon,
    PlanetScale, Cosmos, …) and `postgres://`/`mongodb://`/`redis://` connection-
    string leaks in page bodies.

**Every finding is grounded**: `{name, evidence, source}` — the exact observed
string and where it came from; nothing is inferred without evidence.

**Security/isolation:** `web_scan.validate_url` refuses non-`http(s)` schemes and
any host resolving to a private / loopback / link-local / cloud-metadata /
reserved IP (unless `SCAN_ALLOW_PRIVATE=1`); redirects are re-validated, crawl is
same-origin only. **Known gap:** cloud-provider attribution by hosting-IP ASN/CIDR
is *not* implemented — a site on a bare DigitalOcean/Hetzner droplet reports
`cloud_providers: []` even though the IP is recorded in `web_observations.dns`.

Env: `SCAN_MAX_PAGES`, `SCAN_MAX_DEPTH`, `SCAN_TIMEOUT`, `SCAN_RATE_DELAY`,
`SCAN_MAX_BYTES`, `SCAN_RESPECT_ROBOTS`, `SCAN_USER_AGENT`, `SCAN_ALLOW_PRIVATE`.

The findings flow into `gather_evidence` (§5.10) so canonical assembly maps the
discovered APIs/cloud/data-services/databases onto canonical entity types, and
into the chat KB (§5.12) — the scan feeds the deliverable, it is not a dead-end.

### 5.1c job scan — `build_job_scan`

```
START → fetch_job_postings ─┬→ extract roles            → END
                            ├→ extract tech stack       → END
                            └→ extract position mission → END
```

What is the company hiring for? Job postings are dense technical signal. Logic
in `job_scan.py` (harness); no GPU.

- **`fetch_job_postings`** — resolves the company (explicit `company`, else
  `job_scan.derive_company` from the web-scan TLS-subject org / registrable
  domain), then `job_scan.search()` queries the job board. **Backend is pluggable**
  (`JOBS_BACKEND`, default `indeed`); a paid jobs API (SerpApi/Apify/Bright Data)
  can drop in without touching the graph. The Indeed backend renders the
  `/jobs?q="<company>"` search in headless Chromium and reads the embedded
  `mosaic-provider-jobcards` JSON (robust; falls back to DOM scrape), deduped by
  job key and loosely company-matched. Best-effort full descriptions via
  `/viewjob`; **falls back to the search snippet** when detail pages are blocked.
- **Three detector nodes** (reified taxonomy, Axiom IV) write `job_findings`:
  `extract_roles` (distinct titles + locations + count), `extract_tech_stack`
  (the generic `SKILLS` taxonomy — language/framework/cloud/data_infra/database/
  ml_data/tool — matched in JD/snippet, grounded to the quoted line),
  `extract_position_mission` (lead summary + "you will / responsible for"
  sentences). Every finding is grounded `{…, evidence, source}`.

**Reality / limits (validated live):** Indeed runs DataDome + Cloudflare. The
search path serves the browser and yields roles + snippets reliably; **job
*detail* pages are usually challenged**, so full-JD tech extraction is limited to
the ~160-char snippet unless a paid backend is used. A bot-challenge sets
`blocked=True` with zero postings — **never fabricated**. No discoverable company
→ no-op (representational-green). Scraping is against Indeed ToS; for
client-facing/at-scale use, prefer the pluggable paid backend or an ATS API
(Greenhouse/Lever/Ashby) which returns full structured JDs.

Env: `JOBS_BACKEND`, `INDEED_DOMAIN`, `JOB_MAX_POSTINGS`, plus the shared
`SCAN_*` render knobs. Findings feed `gather_evidence` (§5.10) + chat KB (§5.12).

### 5.2 embed — `build_embed`

```
START → embed_text_4096       → upsert_vectors_falkordb → END
      └→ embed_image_multimodal ↗
```

- **`embed_text_4096`** — 4096-d transcript vectors via Qwen3-Embedding-8B
  (`EMBED_TEXT_URL`, e.g. `:8002`). Returns `{text_4096, dim:4096}`. If the
  endpoint is unset/down, returns counts only (structural stub — never raises).
- **`embed_image_multimodal`** — CLIP-style per-frame vectors (count-only stub
  unless `EMBED_IMAGE_URL` wired).
- **`upsert_vectors_falkordb`** — records the vector node ref in `kg_nodes`.

Both writers target the `_merge` channel `embeddings`, so the parallel branches
fan in cleanly.

### 5.3 analyse frames — `build_analyse_frames`

```
START → VLM analyse 100% of frames (Qwen2.5-VL) ─┬→ caption          → END
                                                 ├→ OCR / full text  → END
                                                 ├→ sensitive data   → END  (subgraph: 11 leaves)
                                                 └→ UI walkthrough    → END  (subgraph: 7 leaves)
```

- **`vlm_analyse_frames`** — the real work. `ThreadPoolExecutor(VLM_WORKERS=16)`
  over **100 % of frames** (no keyframe dedup). Each frame → `_vlm_describe`
  (base64 image + `VLM_PROMPT`, `temperature=0`, `max_tokens=768`). Per-frame
  exceptions are captured as `{frame, error}` records — **never raised** — so one
  bad frame can't fail the run. Progress logged every 100 frames.
- The four feature children are **representational** (`_make_feature` writes a
  `✓` into `frame_features`). `sensitive data` and `UI walkthrough` are
  themselves subgraphs enumerating the 11 `SENSITIVE_TYPES` and 7 `UI_FIELDS` as
  leaf nodes, so the taxonomy is visible in Studio.

**`VLM_PROMPT` extraction contract (current code) — strict JSON:**

```json
{"caption": "<short>",
 "full_text": "<verbatim OCR>",
 "sensitive": [{"type": "password|url|username|name|number|ip|email|api_key|token|connection_string|path|env|command|other", "value": "<exact>"}],
 "ui": {"app": "", "window_title": "", "cursor_xy": [x,y], "cursor_on": "",
        "focused_element": "", "buttons": [], "action": ""}}
```

`_vlm_describe` parses via `_parse_vlm` (regex first-`{`…last-`}` + `json.loads`,
empty dict on failure) and flags `has_sensitive = bool(sensitive)`.

Env: `VLM_MODEL`, `VLM_BASE_URL`, `VLM_API_KEY`, `VLM_WORKERS`.

### 5.4 principles — `build_principles`

Four independent parallel nodes, each writing one slice of
`engineering_principles` (via `_merge`):

| Node | gate_criterion |
|------|----------------|
| `modularity` | no node spans two flows; each node unit-testable in isolation |
| `security` | tenant-scoped queries only; no hardcoded creds; isolation asserted |
| `idempotency` | re-run == no-op; MERGE semantics; checkpointable |
| `scalability` | stateless nodes; horizontal fan-out; cost/latency bounded |

These are static knowledge nodes — the canonical non-negotiables that downstream
quality gates are meant to enforce.

### 5.5 information requirements — `build_requirements`

```
START → retrieve_kg ─┬→ COBIT Intrinsic  → {4 criterion leaves}  → END
                     ├→ COBIT Contextual → {9 criterion leaves}  → END
                     ├→ COBIT Security   → {2 criterion leaves}  → END
                     └→ extract_business_requirements             → END
```

- **`retrieve_kg`** — placeholder for grounded FalkorDB retrieval (no-op).
- **COBIT-5 Information Quality taxonomy** (ISACA 2016, Fig. 1): 3 categories,
  **15 criteria total**, each a leaf node labelled `Name (Relevance)` writing
  `data_eng_requirements["cat:Name"] = {category, relevance}`. The
  High/Medium/Low relevance ratings are the figure's illustration; real
  importance is enterprise-contextual.
  - Intrinsic (4): Accuracy(H), Objectivity(H), Believability(M), Reputation(M)
  - Contextual (9): Relevancy(H), Completeness(H), Currency(L), Appropriate
    Amount(H), Concise Representation(M), Consistent Representation(L),
    Interpretability(H), Understandability(H), Ease of Manipulation(L)
  - Security (2): Availability(M), Restricted Access(H)
- **`extract_business_requirements`** — **stub**, returns
  `["actors","outcomes","constraints"]`.

### 5.6 data requirements — `build_data_requirements`

Nine sibling nodes (fan-out from `START`, fan-in at `END` via `_merge` on
`data_requirements`). Each is a real grounded LLM extraction.

Dimensions: **the 5 V's** — Volume, Velocity, Variety, Veracity, Value — plus
Data Types, Data Sources, Processing, Consumers.

- **`_data_check_evidence`** — bundles `transcript[:6000]` + up to 20 distinct
  frame captions.
- **`_llm_data_check`** — asks the model (`CANON_BASE_URL`/`CANON_MODEL`, i.e.
  the VLM endpoint by default) for *one concise sentence* stating the actual
  requirement for that dimension, grounded in evidence, else exactly
  `"not specified in call"`. `temperature=0`, `max_tokens=120`.
- Result per node: `data_requirements[name] = {checks_for, finding}`.

### 5.7 flows — `build_flows`  *(stub)*

```
START → identify_business_flows → derive_information_flows → END
```

Both return fixed lists `["onboarding","billing","support"]`. The
`information_flows` output is the fan-out driver for the next phase.

### 5.8 generate — `build_generate`  *(stub body, real fan-out shape)*

```
START → dispatch_flows ──conditional(fan_out_flows)──▶ author_langgraph → END
```

- **`fan_out_flows`** returns `[Send("author_langgraph", {"_active_flow": f})
  for f in information_flows]` — true LangGraph map/fan-out.
- **`author_langgraph`** appends `langgraph::<flow>` to `generated_langgraphs`
  (the `add` reducer fans the branches back in). The *spec authoring* itself is
  stubbed.

### 5.9 gates — `build_gates`  *(stub bodies, real refine loop)*

```
START → claude_spec_gates → qwen_build_gates → claude_verify
                                  ▲                   │
                                  └──── "refine" ─────┤ conditional(verify_gate)
                                                "pass"→ END
```

- **`claude_verify`** sets `verification.passed = (refine_count >= 1)` and
  increments `refine_count` — so the loop runs exactly once before passing
  (bounded, deterministic, demonstrates the cycle).
- The gate *implementations* are placeholder lists. This phase encodes the
  intended Qwen-builds → Claude-verifies → refine topology.

### 5.10 assemble canonical model — `build_canonical_model`

The heart of the pipeline: parts in, **one canonical model** out.

```
START → gather_evidence → resolve_canonical_entities → assemble_supply_chain
      → validate_completeness → emit_canonical_model ─┬→ emit_ontology_diagram     → END
                                                      ├→ emit_dataflow_diagram     → END
                                                      └→ emit_value_stream_diagram → END
```

- **`gather_evidence`** — bundles `transcript[:12000]` + distinct frame captions
  (≤40) + distinct UI actions (≤40) + any sensitive items (≤40) → `evidence_bundle`
  (capped 16 000 chars).
- **`resolve_canonical_entities`** — `_llm_extract_model` calls the model with
  `CANON_PROMPT` (data-architect role) → strict JSON of `entities` (8 canonical
  types), `flows`, `value_stream`. Normalises every entity type to present
  (empty lists where none). Writes `canonical_entities`, `supply_chain`,
  `value_stream`.
- **`assemble_supply_chain`** — dedupes flow edges by `(from,to,data)`, drops
  edges with missing endpoints → ordered Source→…→Consumer chain.
- **`validate_completeness`** — engineering check: flags **orphan entities**
  (never appear in any flow) and records `flow_count` into `canonical_model`.
- **`emit_canonical_model`** — materialises `{entities, chain, store:
  "falkordb::canonical_model"}`.
- **Three diagram emitters** call into `canonical_render.py` (each writes PNG +
  SVG, both into `diagrams`):
  - `emit_ontology_diagram` → `render_ontology` — 8 canonical entity types +
    typed relationships, with up to 4 real instances listed per type.
  - `emit_dataflow_diagram` → `render_dataflow` — the supply chain in DFD
    notation; shape/colour by entity type (`TYPE_SHAPE`); falls back to the
    `Source→Acquire→Transform→Store→Serve→Consume` template if no real chain.
  - `emit_value_stream_diagram` → `render_value_stream` — SAFe Development Value
    Stream: trigger → chevron steps → value, with enabling systems linked below
    the steps they support.

**Canonical vocabulary:** entity types = `DataSource, Dataset, Transformation,
InformationProduct, Consumer, Control, Actor, System`; supply-chain stages =
`Source, Acquire, Transform, Store, Serve, Consume`.

Env: `CANON_BASE_URL` (default = `VLM_BASE_URL`), `CANON_MODEL` (default =
`VLM_MODEL`) — point these at `:8000` to run assembly on the coder instead.

### 5.11 dossier — `build_dossier_stage`

```
START → describe_diagrams → compile_pdf → END
```

- **`describe_diagrams`** — VLM image captioning (`build_dossier.describe`) of
  the three rendered PNGs (dfd / ontology / value stream). The model *sees the
  actual image* and writes a 3–4 sentence stakeholder description.
- **`compile_pdf`** — `build_dossier.build()` assembles the **DIKW** PDF
  (reportlab) → `video_test/discovery_dossier.pdf`. Sections: cover → executive
  summary → **D**ata → **I**nformation → **K**nowledge → **W**isdom. Reuses
  `COBIT5` and `DATA_REQUIREMENT_CHECKS` from the graph module for its tables.

### 5.12 chat — `build_chat_stage`

```
START → assemble_chat_context → serve_chat_ui → END
```

- **`assemble_chat_context`** — writes `video_test/chat_context.json`: the KB the
  chat answers from (data_requirements, COBIT criteria, principles,
  canonical_entities, value_stream, supply_chain, transcript excerpt ≤3500).
- **`serve_chat_ui`** — idempotent: probes `:CHAT_PORT/health`; if down,
  `subprocess.Popen` launches `chat_app.py` (detached, `start_new_session`).
  Returns `chat_url`. The UI (stdlib `ThreadingHTTPServer`) answers `/ask` via
  the generator LLM with a **grounded-only** system prompt ("answer ONLY from the
  KNOWLEDGE; if not covered, say so").

Env: `CHAT_PORT` (8095), `CHAT_HOST` (deathstar), and on launch `CHAT_BASE_URL`,
`CHAT_MODEL`.

---

## 6. Per-stage persistence

`_persist_stage(stage)` returns a node that writes
`persisted[stage] = "falkordb::stage/<stage>"`. One such node is inserted after
**every** phase in the backbone (§4), so persistence is a visible, idempotent
(keyed upsert) step in the main flow rather than a side effect. `persisted` uses
`_merge` so the 12 stage writes accumulate.

`persist_langgraphs` (writing `stored_refs`) is **legacy** — defined but not
wired into the current backbone.

---

## 7. Execution model & GPU orchestration

### 7.1 The swap harness — `orchestrate.py`

The graph cannot change which model owns the GPU mid-run, so the runner walks
`PHASES` itself, invoking each subgraph's `.ainvoke(state, {recursion_limit:200})`
in sequence and swapping the resident model **between** phases when
`STAGE_MODEL` demands a different one than is current:

```python
STAGE_MODEL = {"embed":"embed", "analyse frames":"vlm", "data requirements":"vlm",
               "assemble canonical model":"vlm", "dossier":"vlm", "chat":"vlm"}
```

Phases absent from `STAGE_MODEL` (capture, web scan, principles, requirements,
flows, generate, gates) need no GPU model — `web scan` is network/CPU only. The typical swap sequence for a full run is:
**embed** → (one swap) **vlm**, held for all subsequent VLM phases. State threads
through unchanged; the runner prints per-phase timing and the final
`dossier`/`chat_url`.

> Note: `orchestrate.py` invokes each `builder()` directly in a loop — it does
> **not** run the composed `graph` (which has the inter-phase `persist` nodes).
> The persist nodes are part of the Studio/`graph` topology; the swap-runner
> path is the leaner production execution. Keep this distinction in mind when
> debugging: "did it persist?" depends on which entrypoint ran.

### 7.2 `model.sh` mechanics

`stop_gpu()` kills every `nvidia-smi` compute-apps PID (`sudo kill -9`) and polls
until ≥18 GB is free (≤50 s). Then it `nohup`s the requested server and
`wait_ready()` polls `/v1/models` (≤270 s). Targets:

- `vlm` → `serve_vlm.sh` :8001 — Qwen2.5-VL-7B-AWQ, `awq_marlin`, graphs **on**
  (no `--enforce-eager`), `--max-model-len 16384`, `--max-num-seqs 16`,
  `--mm-processor-kwargs '{"max_pixels":1048576}'` (~1 MP frames for solid OCR),
  `--gpu-memory-utilization 0.88`.
- `embed` → `serve_embed.sh` :8002 — Qwen3-Embedding-8B, `--runner pooling`
  (no KV cache), `--max-model-len 8192`, `--gpu-memory-utilization 0.85`.
- `coder` → `local-llm-server/serve.sh` :8000 — the 30B coder.
- `status` → prints VRAM used/free + which of :8000/:8001/:8002 answers.

The 7B VLM (~7 GB weights) cannot co-reside with the 30B coder (~28 GB combined),
which is the entire reason for the swap discipline.

### 7.3 Failure & resilience properties

- **Per-frame VLM errors** are captured, not raised (§5.3) — robust to flaky
  frames.
- **Embedder absence** degrades to count-only stubs — the graph still completes.
- **`chat` is idempotent** — re-running won't double-launch the server.
- **`gates` loop is bounded** by `refine_count` — cannot spin.
- **Diagram render** falls back to template shapes when no real model — never
  empty-renders.
- **Capture** falls back to placeholder frames/transcript with no real video —
  the representational graph runs end-to-end with zero services.

---

## 8. Data contracts (model I/O schemas)

| Boundary | Direction | Schema |
|----------|-----------|--------|
| `VLM_PROMPT` | per-frame, VLM→graph | `{caption, full_text, sensitive[], ui{}}` (§5.3) |
| `CANON_PROMPT` | assembly, LLM→graph | `{entities{8 types}, flows[{from,from_type,to,to_type,data}], value_stream{trigger,value,steps[],systems[{name,steps[]}]}}` |
| data-check | per-dimension, LLM→graph | one sentence or `"not specified in call"` |
| dossier describe | per-diagram, VLM→graph | 3–4 sentence prose |
| chat `/ask` | UI↔LLM | grounded answer over `chat_context.json` |

All JSON parsing goes through `_parse_vlm` (lenient regex extract + `json.loads`,
`{}` on failure). Every model call uses `temperature=0` (chat uses `0.2`).

---

## 9. Auxiliary tooling (harness, not product path)

| Module | Purpose | Notes |
|--------|---------|-------|
| `analyse_video.py` | Standalone batch VLM frame analysis → `<stem>_analyses.jsonl` | Adds a `--scene T` keyframe mode (`select='gt(scene,T)'`) **not** in the main graph; writes per-record `i` + `latency_s`; reuses `_vlm_describe`. |
| `canonical_render.py` | The 3 diagram renderers (pygraphviz) | PNG (preview) + SVG (crisp). `LOAN_VALUE_STREAM` is a reference SAFe figure for verification. |
| `build_dossier.py` | DIKW PDF compiler (reportlab) | `describe()` = VLM captioning. ⚠️ see §10. |
| `chat_app.py` | The chat web server | stdlib http.server; grounded-only system prompt; reads `chat_context.json`. |
| `build_viewer.py` | Chrome-free pan/zoom SVG viewer | `overview.svg` (12-stage flow, with `STAGE_DESC` blurbs), `detail.svg` (`get_graph(xray=True)` — all subgraphs expanded), self-contained `viewer.html`. |
| `animate_run.py` | Animated MP4/GIF of a run | Streams `astream(stream_mode="updates")`, lights nodes pending→active→done over a **fixed** dot layout (pixel-stable), Pillow caption banner, ffmpeg encode. Runs on stubs, no services. |
| `model.sh`/`serve_*.sh` | GPU swap + serve | §7.2 |
| `langgraph.json` | Studio manifest | `dev_framework → ./framework_graph.py:graph` |

---

## 10. Known divergences & technical debt

Engineers extending this must know these — they are real, not cosmetic.

1. **Saved analyses use an older schema.** `video_test/*_analyses.jsonl` (the
   2,046-frame validated run) contains `{caption, ocr, entities, diagram}` with
   **0** sensitive hits — it predates commit `3059845`, which rewrote
   `VLM_PROMPT` to the current `{full_text, sensitive, ui}` contract. Code that
   reads those files expecting the new shape will miss fields; a fresh run
   produces the new shape. Treat the on-disk JSONL as legacy.
2. **`build_dossier.py` is overfit to the sportsbook call.** The cover metadata,
   executive summary, the entire **Knowledge** entity table, and the **Wisdom**
   recommendations are **hardcoded strings**, not read from `state`. Only the
   three diagram *descriptions* are dynamic. This violates the
   generalise-to-any-input requirement and must be parameterised from
   `canonical_model` / `data_requirements` / `value_stream` before the dossier
   can be trusted on a second client. **This is the highest-priority debt.**
3. **Reasoning nodes are representational stubs.** `extract_business_requirements`,
   `identify_business_flows`, `derive_information_flows`, `author_langgraph`, and
   the gate bodies return fixed placeholders. Their *topology* (fan-out, refine
   loop) is real and Studio-renderable; their *content* is not produced yet.
4. **Two execution paths with different topology.** `orchestrate.py` runs the
   bare phase subgraphs in a loop (no inter-phase `persist` nodes); the composed
   `graph` (Studio / `langgraph dev`) includes them. Don't assume persistence
   ran just because `orchestrate.py` completed.
5. **Embedding image vectors are count-only** unless `EMBED_IMAGE_URL` is wired.
6. **Generated binaries are gitignored** (`*.png/svg/pdf/mp4/gif`, `video_test/`,
   `run_anim/`) — the dossier and diagrams are not in version control; only the
   code that regenerates them is.

---

## 11. How to run

**Full pipeline with GPU swaps (production path).** Inputs are additive and each
optional — a video, a URL, or both:
```bash
python orchestrate.py /path/to/discovery_call.mp4              # video only, 100% frames
python orchestrate.py --url https://acme.example.com          # website only
python orchestrate.py --url https://acme.example.com --company "Acme"  # + job board
python orchestrate.py call.mp4 --url https://acme.example.com # both
python orchestrate.py call.mp4 --frame-limit 20 --fps 1       # quick run
```

**Studio (visualise / step, includes persist nodes):**
```bash
langgraph dev --host 0.0.0.0 --port 2025 --no-browser --no-reload
# https://smith.langchain.com/studio/?baseUrl=http://127.0.0.1:2025
```

**Models (one at a time):**
```bash
./model.sh vlm     # :8001  analyse / data-reqs / assembly / dossier / chat
./model.sh embed   # :8002  embed stage (4096-d)
./model.sh coder   # :8000  optional heavier reasoning
./model.sh status
```

**Static artifacts:**
```bash
python build_viewer.py      # overview.svg + detail.svg + viewer.html
python animate_run.py       # framework_run.mp4 / .gif (stub run, no services)
python canonical_render.py  # template diagrams + LOAN_VALUE_STREAM reference
```

**Dependencies:** `langgraph`, `langgraph-cli[inmem]`, `openai`,
`faster-whisper`, `pygraphviz`, `reportlab`, `Pillow`, **`playwright` (+
`playwright install chromium` — required by the web-scan phase for DOM-level API
discovery)**; `ffmpeg`; a vLLM server for the models.

---

## 12. Extension checklist

When adding or modifying a phase:

- [ ] Add the `(name, builder)` to `PHASES` — it auto-wires into the backbone +
  gets a `persist` node, and auto-appears in `orchestrate.py`/`build_viewer.py`.
- [ ] If GPU-bound, add `name → model` to `STAGE_MODEL` in `orchestrate.py`.
- [ ] Any channel written by parallel branches / `Send` / a parallel-terminal
  subgraph **must** declare a `_merge`/`add`/`_keep` reducer (§3.1).
- [ ] Keep node bodies single-responsibility and unit-testable (modularity gate).
- [ ] Make writes idempotent — upsert/keyed, re-run == no-op (idempotency gate).
- [ ] Ground every model output in extracted evidence; never hardcode the answer
  (see §10.2 for the anti-pattern to avoid).
- [ ] Render any new taxonomy as visible leaf nodes, not hidden logic (axiom 4).
- [ ] Add a fallback path so the phase runs with no services (representational
  build must stay green).
```
