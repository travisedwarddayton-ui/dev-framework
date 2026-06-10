# dev-framework

A LangGraph pipeline that turns a **discovery-call recording** into structured
engineering knowledge — reconstructing the client's information value chain and
producing a dossier and an interactive "talk to the requirements" chat.

Everything is a **graph node** (no side scripts in the product path). The graph
is the deliverable; `orchestrate.py` just drives it with GPU model-swaps.

## Pipeline

```
capture → embed → analyse frames → principles → information requirements
  → data requirements → flows → generate → gates → assemble canonical model
  → dossier → chat
```
(each stage is followed by a `persist … to FalkorDB` node)

- **capture** — ffmpeg frame extraction + faster-whisper transcript
- **embed** — 4096-d text vectors (Qwen3-Embedding-8B) + multimodal image vectors → FalkorDB
- **analyse frames** — Qwen2.5-VL over 100% of frames, extracting per frame:
  `caption`, `OCR/full_text`, **sensitive data** (url/ip/username/password/api_key/
  token/connection_string/path/env/email/command), and the **UI walkthrough**
  (app/window/cursor_xy/cursor_on/focused_element/buttons/action)
- **information requirements** — COBIT 5 information-quality criteria
- **data requirements** — the 5 V's + data types/sources/processing/consumers (real LLM extraction)
- **assemble canonical model** — reconstructs the information supply chain and emits three diagrams:
  **Data Ontology**, **Data Flow Diagram**, **SAFe Development Value Stream**
- **dossier** — compiles the **DIKW** PDF (Data · Information · Knowledge · Wisdom)
  with LLM-written descriptions of each diagram
- **chat** — stands up a web UI to query the extracted requirements

## Run

One command, video → dossier + chat (handles the GPU model swaps per phase):

```bash
python orchestrate.py /path/to/discovery_call.mp4            # 100% of frames
python orchestrate.py call.mp4 --frame-limit 20 --fps 1      # quick run
```

Visualise / step the graph in LangGraph Studio:

```bash
langgraph dev --host 0.0.0.0 --port 2025 --no-browser --no-reload
# open https://smith.langchain.com/studio/?baseUrl=http://127.0.0.1:2025
```

## Models (swap, don't co-reside)

One 24 GB GPU, one model at a time — `model.sh` swaps which is resident:

```bash
./model.sh vlm     # Qwen2.5-VL-7B-AWQ   (analyse / assembly / dossier / chat)  :8001
./model.sh embed   # Qwen3-Embedding-8B  (embed stage, 4096-d)                  :8002
./model.sh coder   # Qwen3-Coder-30B     (heavier reasoning, optional)          :8000
./model.sh status
```

## Components

| File | Role |
|---|---|
| `framework_graph.py` | the graph: state, all phase subgraphs, `PHASES` |
| `orchestrate.py` | one-command runner with per-phase model swaps |
| `canonical_render.py` | renders the ontology / DFD / value-stream diagrams |
| `build_dossier.py` | compiles the DIKW dossier PDF (called from the `dossier` node) |
| `chat_app.py` | the "talk to the requirements" web UI (launched by the `chat` node) |
| `model.sh` / `serve_vlm.sh` / `serve_embed.sh` | GPU model swap + serve scripts |
| `langgraph.json` | LangGraph Studio manifest |
| `animate_run.py` | renders an animated run (MP4/GIF) of the graph |

Requires: `langgraph`, `langgraph-cli[inmem]`, `openai`, `faster-whisper`,
`pygraphviz`, `reportlab`, `Pillow`; ffmpeg; a vLLM server for the models.
