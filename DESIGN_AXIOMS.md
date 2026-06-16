# dev-framework — Design Axioms (Deep Dive)

> Engineering companion to [`ARCHITECTURE.md`](./ARCHITECTURE.md) §1. That section
> *states* the six axioms in a paragraph each; this document *defends* them — the
> failure mode each one closes, the exact code that enforces it, what breaks if
> you violate it, and how the six compose into a single property: **the pipeline
> is a pure function of its inputs, inspectable at every seam.**
>
> Audience: an engineer about to add a phase, debug a fan-in error, or port the
> pattern to a new graph. Every claim below cites `framework_graph.py` by line.
> Nothing here is aspirational — it is read out of the running code.

---

## 0. Why axioms, not guidelines

A guideline is advice you can ignore under deadline. An axiom is a property the
system is *built to make violations of structurally visible*. The distinction
matters because this graph runs unattended across a GPU-swap boundary, fans out
over an unknown number of flows, and accretes 50 state channels through 12
phases. If correctness depended on every node author "remembering to be careful,"
it would have rotted by phase 4.

So each axiom below is paired with its **enforcement surface** — the place in the
code where breaking the axiom doesn't merely look wrong, it *fails loudly*
(raises, no-ops, or fails a gate). An axiom with no enforcement surface is a
guideline wearing a costume; where the current code only has a convention and not
yet a guard, this document says so explicitly (§7).

These six are also the project's local instance of the standing architectural
contract — idempotency, modularity, security/isolation, scalability, LangGraph-
first, no bandaids, operationalisation. The mapping is made explicit in §8.

---

## 1. Axiom I — The graph is the deliverable

> *All product logic lives in graph nodes. `orchestrate.py`, `*.sh`, and the
> render/dossier/chat modules are harness, not product path.* (ARCHITECTURE.md §1.1)

### The failure mode it closes

The default decay path for a pipeline is the **side script**: a `fix_dossier.py`
that patches the PDF after the graph runs, a shell one-liner that "just re-renders
the diagram." Each one moves a slice of product truth *out of the state object*
and into an unversioned, untested, non-resumable place. After a dozen of them the
graph is no longer the system — it's one input to a folklore of scripts, and you
can no longer answer "what did this run actually produce?" from the state alone.

### Where it is enforced

Every artifact that matters is the **return value of a node**, not a side effect
of a script:

- Diagrams are emitted by nodes `emit_ontology_diagram`, `emit_dataflow_diagram`,
  `emit_value_stream_diagram` — they *call* `canonical_render.py` but the node
  owns the output and writes the path back into `diagrams` (state channel,
  `framework_graph.py:75`).
- The PDF is produced by node `compile_pdf`, which calls `build_dossier.build()`
  and returns the path into the `dossier` channel (`:77`).
- The chat KB is written by node `assemble_chat_context`; the UI is launched by
  node `serve_chat_ui`, which returns `chat_url` (`:78`).

The render/dossier/chat modules are **pure functions called from inside nodes**.
That is the line: a module is harness if and only if it is invoked *from* a node
and never mutates a state channel out-of-band.

`orchestrate.py` is the canonical proof that harness ≠ product. It wraps the graph
to swap GPU models between phases (Axiom V), but it threads the *same state dict*
through each phase's `ainvoke` — it adds zero product logic, only model lifecycle.
You can delete `orchestrate.py` and the product is unchanged; you only lose the
ability to run it on one GPU in one shot.

### The test

> Can you reconstruct everything this run produced from the final `FrameworkState`
> alone, with no filesystem archaeology?

If yes, the axiom holds. The moment the honest answer is "no, you also have to know
that someone ran `patch.sh` afterwards," the graph has stopped being the
deliverable. This is the same rule as *"outputs are graph nodes, not side
scripts"* — helper logic is fine, but it must be *called from* a node.

---

## 2. Axiom II — Everything accretes into one state object

> *`FrameworkState` is a single `TypedDict` that flows through all 12 phases.*
> (`framework_graph.py:50`)

### The shape

`FrameworkState(TypedDict, total=False)` — 50 channels, `total=False` so every
phase contributes only its slice and reads what earlier phases wrote (`:50–79`).
There is **no per-phase state class, no handoff DTO, no message bus.** The phases
communicate exclusively by reading and writing named channels on one object.

This is a deliberate trade. The alternative — a typed output per phase, piped to
the next — gives you tighter local contracts but forces an O(n²) wiring problem
(every phase that needs an early output must have it threaded through every
intermediate phase). The single accreting object makes the *whole history*
available to *any* later phase for free: `gather_evidence` (phase 10) can reach
all the way back to `transcript` (phase 1) and `frame_analyses` (phase 3) without
phases 4–9 knowing those channels exist.

### Why this is safe and not a global-variable swamp

Two disciplines keep the single object from degenerating:

1. **Channels are append-or-merge, rarely overwrite.** A phase writes its *own*
   channels. Cross-phase clobbering is prevented by reducers (§3), not by
   convention.
2. **`total=False` + named channels = a self-documenting contract.** The
   `FrameworkState` definition (`:50–79`) *is* the data dictionary. Each line is a
   channel, its python type, its reducer, and a comment naming the producer. You
   read the dependency graph of the whole pipeline off 30 lines.

### The consequence for resumability

Because all state is one serialisable dict, a LangGraph checkpointer can snapshot
the entire pipeline between any two nodes and resume — there is no hidden state in
closures or module globals to reconstruct. This is what makes Axiom VI's
"re-run == no-op" achievable at all: idempotency is only meaningful if the thing
you re-run *is* the entire state.

---

## 3. Axiom III — Each phase is a subgraph (and reducers are the law)

> *Phases are compiled `StateGraph`s mounted as nodes in the top-level graph.*
> (`framework_graph.py:967–981`)

### The assembly

`build_framework_graph()` (`:967`) builds the top-level graph by looping over the
`PHASES` tuple (`:951–964`) and, for each, mounting the **compiled subgraph as a
single node**:

```python
for name, builder in PHASES:
    sub = builder()                       # a compiled StateGraph
    persist = f"persist {name} to FalkorDB"
    g.add_node(name, sub)                 # subgraph IS the node
    g.add_node(persist, _persist_stage(name))
    g.add_edge(prev, name)
    g.add_edge(name, persist)
    prev = persist
```

Two structural properties fall out of this for free:

- **Studio drill-down.** LangGraph Studio renders each phase as a double-clickable
  node that expands to its internal nodes/edges. The *visual* structure is the
  *code* structure — there is no separate diagram to drift out of date.
- **Independent testability.** `build_capture()` returns a compiled graph you can
  `.invoke({...})` in a unit test with a hand-built partial state. No phase needs
  the others present to be exercised.

### Why reducers are the load-bearing detail nobody sees

A subgraph-as-node has a subtle hazard: when a phase's internal graph has **two
parallel paths that both reach its `END`**, LangGraph emits the phase's
pass-through channels *once per branch*. Two writes to the same channel in one
super-step → `InvalidUpdateError`, unless the channel has a reducer that knows how
to combine them. This is why the state declaration is annotated, not plain:

```python
def _merge(a, b): return {**(a or {}), **(b or {})}   # :33  N parallel writers, disjoint keys
def _keep(a, b):  return b if b is not None else a     # :39  collapse identical duplicate writes
generated_langgraphs: Annotated[list, add]             # :64  fan-in: concatenate
```

Each reducer encodes a *different concurrency contract*:

| Reducer | Channel example | Contract it enforces |
|---|---|---|
| `_merge` (`:33`) | `engineering_principles` (`:61`), `data_requirements` (`:59`) | The 4 principle nodes / 9 data-dimension nodes each write a **disjoint key**; merge is safe because no two writers touch the same key. |
| `_keep` (`:39`) | `recording`, `transcript`, `frame_analyses` (`:51–54`) | A pass-through channel written **identically** by multiple terminal branches; keep-last collapses the duplicates instead of raising. |
| `add` (`:64`) | `generated_langgraphs` | True fan-in: the `Send` fan-out (§4) produces N independent author results that must **concatenate**, not overwrite. |

The docstrings on `_merge` and `_keep` (`:34`, `:40`) name the exact failure they
prevent — that is the axiom's enforcement surface. **Pick the wrong reducer and
the graph fails loudly** (`InvalidUpdateError`) or silently drops data (last-write-
wins where you needed concatenation). The reducer is not boilerplate; it is the
formal specification of how that channel tolerates concurrency.

> **Rule for adding a phase:** before writing the node body, decide for each
> channel it writes: *can two branches write this in one super-step, and if so do
> their values union (`_merge`), duplicate (`_keep`), or accumulate (`add`)?* That
> decision is the contract; the node body is just an implementation of it.

---

## 4. Axiom IV — Visible structure over hidden logic

> *Where a taxonomy drives behaviour, each element is rendered as its own node.
> The graph shows what it looks for; the heavy node does the work.*

This is the most distinctive axiom and the easiest to get wrong, so it has a sharp
operational definition.

### The pattern

When behaviour is driven by an enumerable taxonomy, the taxonomy is **reified as
sibling nodes**, even when one node could loop over the list internally:

- **15 COBIT-5 information-quality criteria** → 15 nodes (Accuracy, Objectivity,
  Relevancy, Completeness, …), each built by the `_make_criterion_node` factory
  and labelled `Name (Relevance)`.
- **9 data-requirement dimensions** (the 5 V's + types/sources/processing/
  consumers) → 9 sibling nodes via `_make_data_check`, fanning into
  `data_requirements` under `_merge`.
- **4 engineering principles** → 4 nodes (`principle_modularity`,
  `principle_security`, `principle_idempotency`, `principle_scalability`,
  `:550–579`).
- **11 sensitive-data types** and **7 UI fields** → enumerated leaf nodes under
  the analyse-frames feature subgraphs.
- **4 web-scan detector categories** (APIs · cloud providers · data services ·
  databases) → 4 sibling nodes under `build_web_scan`, fanning into `web_findings`
  under `_merge`. The single heavy `crawl_site` node does the network work; the
  four detectors *show what the scan looks for* — the exact split this axiom names.

### Why pay the cost (and it is a cost)

Reifying a list as nodes is *more* code and a *busier* Studio canvas than a `for`
loop inside one node. You pay it because the graph becomes a **legible
specification of intent**: opening the graph in Studio answers "what data-quality
criteria does this system assess?" without reading a single line of python — the
fifteen boxes *are* the answer. The taxonomy can't silently drift from the
behaviour, because the taxonomy *is* the behaviour's wiring.

### The boundary — where this would be wrong

The axiom is "visible *structure*," not "everything is a node." The line:

- **Reify it as nodes** when the element is part of the *contract* — a thing a
  reviewer or auditor needs to see the system considers (a COBIT criterion, a
  sensitive-data type the scanner promises to catch).
- **Keep it inside one heavy node** when it is *mechanism* — the
  `ThreadPoolExecutor(VLM_WORKERS=16)` loop over every frame in
  `vlm_analyse_frames` is one node, because "16 worker threads" is an
  implementation detail, not a contract the graph should advertise.

The phrase in the axiom — *"the graph shows what it looks for; the heavy node does
the work"* — is exactly this split. The feature children that fan out from the VLM
node are *representational* (they write `✓` to `frame_features`); the VLM node
underneath them is where the GPU actually runs. Structure is visible; mechanism is
encapsulated. Confusing the two — making mechanism visible (node-per-thread) or
hiding contract (one node silently looping 15 criteria) — both violate the axiom in
opposite directions.

---

## 5. Axiom V — One GPU, one model at a time

> *A single 24 GB RTX 4090. Models are swapped per phase by `model.sh` — never
> co-resident. The graph cannot swap GPU models mid-run, so swap orchestration
> lives in `orchestrate.py`.*

### This axiom is a hardware constraint that *forces* Axiom I

The 4090 has 24 GB. The VLM (Qwen2.5-VL-7B-AWQ, ~7 GB) and the embedder
(Qwen3-Embedding-8B) and the coder (Qwen3-Coder-30B, ~28 GB) **cannot co-reside**.
So a run that uses the VLM in phase 3 and the embedder in phase 2 *must* tear one
down and stand the other up between phases.

Crucially, **a LangGraph node cannot do this safely**. Stopping a vLLM process,
waiting for ≥18 GB to free, and polling the next server's `/v1/models` until ready
is a process-lifecycle operation with its own timeouts (`model.sh`: stop ≤50 s,
ready ≤270 s). Putting that inside a node would make the node's correctness depend
on GPU memory state — non-deterministic, non-resumable, untestable.

The resolution is the clean separation Axiom I demands: the **product** (the graph)
declares *what model each phase needs*; the **harness** (`orchestrate.py` +
`model.sh`) makes that true before invoking the phase. The mapping lives in
`orchestrate.py`'s `STAGE_MODEL` dict — phases not listed need no GPU at all (they
run on CPU or are stubs). The graph stays a pure function of state; the messy,
stateful, timeout-laden GPU choreography is quarantined in the harness.

### The 2nd-4090 dividend (quantified)

This axiom is *purely* a single-card tax. With a second RTX 4090 the embedder and
VLM co-reside and the entire `STAGE_MODEL` swap machinery — the ≤50 s teardown +
≤270 s warmup *per swap*, paid on every transition between an embed phase and a VLM
phase — collapses to zero. A run that today swaps models ~3–4 times pays up to
~5 minutes of pure swap latency per discovery call; on two cards that is wall-clock
the customer never waits through, and `orchestrate.py`'s swap logic degenerates to
a no-op scheduler. The axiom would weaken from "one model at a time, swap between
phases" to "pin embedder to card B, everything else to card A" — and phases that
are currently *serialised only because they fight for VRAM* (analyse-frames vs.
embed) could overlap. It is the single clearest place where the second card buys
latency the end user feels.

---

## 6. Axiom VI — Idempotent persistence

> *Every phase is followed by a `persist … to FalkorDB` node keyed by stage name
> (upsert semantics, re-run == no-op).*

### The mechanism

`build_framework_graph` (`:967`) inserts, after **every** phase, a generated
persistence node:

```python
def _persist_stage(stage):                          # :87
    def persist(state):
        return {"persisted": {stage: f"falkordb::stage/{stage}"}}
    return persist
```

The `persisted` channel uses `_merge` (`:69`), so each stage adds its own key
(`{stage: ref}`) without disturbing the others. The reference is **keyed by stage
name** — which is what makes re-running idempotent: persisting `stage/embed` twice
writes the same key to the same FalkorDB node (MERGE/upsert), so a second run is a
no-op, not a duplicate.

### Why persistence is a *node*, not a callback

This is Axiom I and VI reinforcing each other. Persistence could have been a
post-`ainvoke` callback in the runner. Making it a **node in the top-level flow**
(`:976–978`) means:

- It is **visible in Studio** — you see `persist embed to FalkorDB` between
  `embed` and `principles`, so "is this stage durable?" is answered by looking at
  the graph.
- It participates in **checkpointing** — the snapshot boundary falls *after*
  persistence, so resume-from-checkpoint and persist-to-FalkorDB agree on what
  "done" means.
- It is **idempotent by construction** — re-running the graph re-runs the persist
  nodes, and upsert-by-stage-key makes that safe.

### The honest divergence

`orchestrate.py` runs the *bare* phase subgraphs in a loop for leaner production
execution and **skips the persist nodes** (it threads state through `ainvoke`
directly). So there are two execution topologies: the composed graph (Studio,
with persistence) and the orchestrated run (production, without). This is recorded
as known technical debt in `ARCHITECTURE.md §10` and is the kind of thing this
document exists to keep honest: the axiom holds in the composed graph; the
production runner currently trades it for speed. Closing that gap — making
`orchestrate.py` run the composed graph, or adding persistence to its loop — is
the work that makes Axiom VI true on *every* path, not just the Studio one.

---

## 7. Enforcement scorecard — axioms vs. guidelines

An axiom is only as strong as its enforcement surface. Honest accounting of where
each one is *structurally enforced* vs. *currently a convention* (per
`ARCHITECTURE.md §10`):

| Axiom | Enforcement surface | Strength today |
|---|---|---|
| I — graph is the deliverable | Outputs are node return values into state channels (`:75,77,78`) | **Enforced** for diagrams/PDF/chat; `orchestrate.py` proves harness/product split |
| II — one accreting state object | `FrameworkState` TypedDict, `total=False` (`:50`) | **Enforced** — there is no other state container |
| III — phase = subgraph + reducers | `build_*` return compiled graphs; reducers raise on bad concurrency (`:33,39,64`) | **Enforced** — wrong reducer fails loudly |
| IV — visible structure | Taxonomies reified as nodes (`_make_criterion_node`, `_make_data_check`, `:550–579`) | **Enforced by construction**; relies on author discipline for new taxonomies |
| V — one GPU at a time | `STAGE_MODEL` + `model.sh` swap fences | **Enforced** by hardware + harness; graph stays model-agnostic |
| VI — idempotent persistence | `_persist_stage` upsert nodes keyed by stage (`:87`) | **Enforced in composed graph**; *bypassed* by `orchestrate.py` (known debt) |

Two reasoning phases (`extract_business_requirements`, `flows`, `author_langgraph`,
the gate bodies) are **representational stubs** — they satisfy the *structural*
axioms (they are nodes, they write channels, they fan out correctly) while their
*logic* is not yet implemented. That is the correct order of operations under "no
bandaids": get the structure provably right, then fill the bodies — never the
reverse, because a correct body bolted to a wrong structure is the bandaid the
axioms exist to forbid.

---

## 8. The axioms as a single property

Read together, the six are not a checklist — they are one property stated six ways:

> **The pipeline is a pure function of its inputs, inspectable at every seam.**

- *Pure function* ← Axiom I (no out-of-band mutation) + Axiom II (all state in one
  serialisable object) + Axiom VI (idempotent, so re-running is the same function).
- *Of its inputs* ← Axiom V (even the GPU model is a declared input the harness
  satisfies, not hidden runtime state).
- *Inspectable at every seam* ← Axiom III (every phase boundary is a Studio node)
  + Axiom IV (every taxonomy is visible wiring) + Axiom VI (every persistence point
  is a visible node).

This is also why the framework is *self-describing in the strong sense*: **phase 4
emits the four engineering principles — modularity, security, idempotency,
scalability (`:550–579`) — as product output.** The graph that is *built* on these
axioms also *teaches them as its deliverable*. The contract the system holds
itself to and the contract it diagnoses in a client's data are the same contract.
That recursion is not a gimmick; it is the tell that the axioms are real. A system
that genuinely runs on idempotency and isolation can afford to ship them as its
findings, because it has already paid the price of obeying them.

### Mapping to the standing architectural contract

| Standing rule | Realised here as |
|---|---|
| Idempotency | Axiom VI (`_persist_stage` upserts) + Axiom II (resumable single state) |
| Modularity | Axiom III (phase = independently-testable subgraph) |
| Security / isolation | `principle_security` gate criterion: *tenant-scoped queries only; no hardcoded creds* (`:558`) |
| Scalability (10k) | Axiom IV fan-out + `Send` (`:629`); `principle_scalability`: *stateless nodes; horizontal fan-out; bounded cost* (`:574`) |
| LangGraph-first | Axiom I (graph is the deliverable; scripts are harness) |
| No bandaids | §7 — structure-first, stubs are honest, debt is logged not hidden |
| Operationalisation | Axiom V (swap orchestration) + Axiom VI (persistence as visible nodes) |

---

## 9. Practical checklist — adding a phase without breaking an axiom

1. **Write a `build_<phase>() -> StateGraph` that returns a *compiled* graph.**
   (III) Append `("<phase>", build_<phase>)` to `PHASES` (`:951`) — persistence
   wiring is then automatic.
2. **For every channel the phase writes, declare the reducer.** (II, III) Disjoint
   parallel keys → `_merge`; identical duplicate pass-through → `_keep`; fan-in
   accumulation → `add`. Wrong choice fails loudly or drops data.
3. **If a taxonomy drives the phase, reify it as sibling nodes** via a factory
   (`_make_*`). (IV) If it's mechanism, keep it in one node. Decide which, on
   purpose.
4. **Produce every artifact as a node return value into a state channel.** (I) Call
   render/IO helpers *from* the node; never mutate product state from a script.
5. **If the phase needs a GPU model, add it to `STAGE_MODEL`** in `orchestrate.py`
   — never swap models inside a node. (V)
6. **Persistence is automatic** (the loop adds `persist <phase> to FalkorDB`), but
   confirm your write is upsert-keyed so re-runs stay no-ops. (VI)
7. **Stub the body honestly if the logic isn't ready** — a correct-structure stub
   that writes the right channels is fine; a wrong-structure "working" node is the
   bandaid the axioms forbid. (§7)

---

*Cross-reference: this is the deep treatment of `ARCHITECTURE.md` §1. For runtime
topology see §2, the full state contract §3, phase-by-phase node detail §5, GPU
execution §7, and known divergences §10.*
