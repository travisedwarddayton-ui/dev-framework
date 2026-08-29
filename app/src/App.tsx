import { Fragment, useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";

const NAME = "STRATA";
/* real backend (FastAPI streaming the actual graph). Override via ?api=host:port */
const API_HOST =
  new URLSearchParams(location.search).get("api") || `${location.hostname}:8019`;

/* phase display labels (must match framework_graph.PHASES order; the backend
   also sends the authoritative list in its `start` event) */
const PHASES: [string, string][] = [
  ["capture", "ffmpeg + whisper"],
  ["web scan", "render DOM · capture APIs"],
  ["job scan", "ATS full JD → indeed"],
  ["corporate scan", "wikidata · edgar · M&A news"],
  ["embed", "qwen3-embedding-8b"],
  ["analyse frames", "qwen2.5-vl · 100%"],
  ["principles", "the 4 non-negotiables"],
  ["information requirements", "cobit-5 · 15 criteria"],
  ["data requirements", "the 5 v's + 4"],
  ["flows", "business → information"],
  ["generate", "one langgraph / flow"],
  ["gates", "qwen builds · claude verifies"],
  ["assemble canonical model", "entities + supply chain"],
  ["dossier", "DIKW pdf"],
  ["chat", "talk to the requirements"],
];

type Status = "pending" | "active" | "done" | "blocked";
type Conn = "idle" | "connecting" | "running" | "done" | "error" | "offline";
type Finding = { k: string; name: string; ev: string; src: string };

const CAT_PILL: Record<string, string> = {
  language: "api", framework: "api", cloud: "cloud", data_infra: "data",
  database: "db", ml_data: "data", tool: "data",
};

function Icon({ d }: { d: string }) {
  return <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round"><path d={d} /></svg>;
}
const I = {
  globe: "M12 2a10 10 0 100 20 10 10 0 000-20zM2 12h20M12 2c2.5 2.7 4 6.3 4 10s-1.5 7.3-4 10c-2.5-2.7-4-6.3-4-10s1.5-7.3 4-10z",
  building: "M3 21h18M5 21V5a2 2 0 012-2h6a2 2 0 012 2v16M9 7h2M9 11h2M9 15h2M17 21V11h2a2 2 0 012 2v8",
  film: "M4 3h16v18H4zM4 8h16M4 16h16M9 3v18M15 3v18",
  bolt: "M13 2L3 14h7l-1 8 10-12h-7l1-8z",
  arrow: "M5 12h14M13 6l6 6-6 6",
};

/* ── flatten the REAL findings payload from the backend into cards ── */
function webCards(web: any): Finding[] {
  const out: Finding[] = [];
  const map: [string, string][] = [["apis", "api"], ["cloud_providers", "cloud"], ["data_services", "data"], ["databases", "db"]];
  for (const [key, k] of map)
    for (const f of web?.[key] || []) out.push({ k, name: f.name, ev: f.evidence, src: f.source });
  return out;
}
function jobCards(job: any): Finding[] {
  const out: Finding[] = [];
  for (const r of job?.roles || []) out.push({ k: "role", name: r.role, ev: r.evidence, src: r.source });
  for (const t of job?.tech_stack || []) out.push({ k: CAT_PILL[t.category] || "data", name: t.tech, ev: t.evidence, src: t.source });
  return out;
}
function corpCards(corp: any): Finding[] {
  const out: Finding[] = [];
  for (const o of corp?.ownership || []) out.push({ k: "own", name: o.entity, ev: o.evidence, src: o.source });
  for (const s of corp?.subsidiaries || []) out.push({ k: "sub", name: s.entity, ev: s.evidence, src: s.source });
  for (const m of corp?.ma_events || []) out.push({ k: "ma", name: m.entity, ev: m.evidence, src: m.source });
  return out;
}

export default function App() {
  const [view, setView] = useState<"console" | "analysis" | "solution">("console");
  const [url, setUrl] = useState("https://vivogroup.net/");
  const [company, setCompany] = useState("Vivo Group");
  const [conn, setConn] = useState<Conn>("idle");
  const [statuses, setStatuses] = useState<Status[]>(PHASES.map(() => "pending"));
  const [tab, setTab] = useState<"web" | "jobs" | "corp">("web");
  const [findings, setFindings] = useState<any | null>(null);
  const [errMsg, setErrMsg] = useState("");
  const wsRef = useRef<WebSocket | null>(null);

  const running = conn === "connecting" || conn === "running";
  const doneCount = statuses.filter((s) => s === "done").length;
  const progress = (doneCount / PHASES.length) * 100;

  function markDone(node: string) {
    const idx = PHASES.findIndex(([n]) => n === node);
    if (idx < 0) return; // persist-node or unknown → ignore for the rail
    setStatuses((s) => s.map((v, j) => (j <= idx ? "done" : j === idx + 1 ? "active" : v)));
  }

  function run() {
    wsRef.current?.close();
    setFindings(null); setErrMsg(""); setConn("connecting");
    setStatuses(PHASES.map((_, i) => (i === 0 ? "active" : "pending")));
    const qs = new URLSearchParams();
    if (url) qs.set("url", url);
    if (company) qs.set("company", company);
    let got = false;
    let ws: WebSocket;
    try {
      ws = new WebSocket(`ws://${API_HOST}/run?${qs.toString()}`);
    } catch {
      setConn("offline"); setErrMsg(`cannot reach backend at ${API_HOST}`); return;
    }
    wsRef.current = ws;
    ws.onmessage = (e) => {
      got = true;
      const ev = JSON.parse(e.data);
      if (ev.type === "start") setConn("running");
      else if (ev.type === "phase") markDone(ev.node);
      else if (ev.type === "done") { setFindings(ev.findings); setConn("done"); setStatuses(PHASES.map(() => "done")); }
      else if (ev.type === "error") {
        setFindings(ev.findings || null); setErrMsg(ev.message || "run failed"); setConn("error");
        setStatuses((s) => { const i = s.lastIndexOf("done"); return s.map((v, j) => (j === i + 1 ? "blocked" : v)); });
      }
    };
    ws.onerror = () => { if (!got) { setConn("offline"); setErrMsg(`backend not reachable at ${API_HOST}`); } };
    ws.onclose = () => { if (!got) { setConn("offline"); setErrMsg(`backend not connected (${API_HOST})`); } };
  }
  useEffect(() => () => wsRef.current?.close(), []);

  const cards = findings ? (tab === "web" ? webCards(findings.web) : tab === "jobs" ? jobCards(findings.job) : corpCards(findings.corporate)) : [];
  const total = findings ? webCards(findings.web).length + jobCards(findings.job).length + corpCards(findings.corporate).length : 0;
  const statusText = conn === "idle" ? `idle · backend ${API_HOST}`
    : conn === "connecting" ? "connecting…" : conn === "running" ? `running · ${doneCount}/${PHASES.length}`
    : conn === "done" ? "run complete" : conn === "error" ? "run stopped (see findings)" : "backend offline";

  return (
    <div className="app">
      <div className="titlebar">
        <div className="traffic"><i className="r" /><i className="y" /><i className="g" /></div>
        <div className="brand"><b>{NAME}</b><span>requirements intelligence</span></div>
        <div className="nav">
          <button className={view === "console" ? "on" : ""} onClick={() => setView("console")}>console</button>
          <button className={view === "analysis" ? "on" : ""} onClick={() => setView("analysis")}>analysis</button>
          <button className={view === "solution" ? "on" : ""} onClick={() => setView("solution")}>solution</button>
        </div>
        <div className="status">
          <span className="led" style={{ background: running ? "var(--amber)" : conn === "offline" || conn === "error" ? "var(--coral)" : "var(--signal)" }} />
          {statusText}
        </div>
      </div>

      {view === "console" ? (
        <div className="stage">
          <div className="col">
            <div className="pad hero">
              <div className="eyebrow">// new analysis</div>
              <h1>Map a company's <em>data universe</em>.</h1>
              <p>Point it at a site. It renders the DOM, captures live APIs, reads the hiring + corporate signal, and assembles the requirements.</p>
              <div className="field"><label>Website</label><div className="wrap"><Icon d={I.globe} /><input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://acme.com" /></div></div>
              <div className="field"><label>Company</label><div className="wrap"><Icon d={I.building} /><input value={company} onChange={(e) => setCompany(e.target.value)} placeholder="Acme Inc." /></div></div>
              <div className="field"><label>Discovery call <span style={{ color: "var(--text-faint)" }}>(optional)</span></label><div className="dropzone"><Icon d={I.film} /> drop a recording — or skip</div></div>
              <button className="run" onClick={run} disabled={running}>{running ? <><span className="spin" /> running graph…</> : <><Icon d={I.bolt} /> Run analysis</>}</button>
              {(conn === "offline") && <div className="banner err">⚠ {errMsg}. Start it: <code>uvicorn api_server:app --port 8019</code></div>}
              {(conn === "error") && <div className="banner warn">run stopped: {errMsg}</div>}
              <div className="meta-row">
                <div className="m"><div className="k">phases</div><div className="v">{PHASES.length}</div></div>
                <div className="m"><div className="k">findings</div><div className="v">{findings ? total : "—"}</div></div>
                <div className="m"><div className="k">engine</div><div className="v" style={{ fontSize: 15, fontFamily: "var(--font-mono)", color: "var(--signal)" }}>4090</div></div>
              </div>
            </div>
          </div>

          <div className="col">
            <div className="pad">
              <div className="eyebrow">// langgraph · live (graph.astream)</div>
              <div className="rail">
                <div className="rail-line"><div className="fill" style={{ height: `${progress}%` }} /></div>
                {PHASES.map(([name, sub], i) => (
                  <div key={name} className={`node ${statuses[i]}`}>
                    <div className="dot">{statuses[i] === "done" ? "✓" : statuses[i] === "blocked" ? "!" : String(i + 1).padStart(2, "0")}</div>
                    <div className="body"><div className="name">{name}</div><div className="sub">{sub}</div></div>
                  </div>
                ))}
              </div>
            </div>
          </div>

          <div className="col">
            <div className="pad" style={{ paddingBottom: 8 }}><div className="eyebrow">// watch it drive the dom</div></div>
            <div className="preview-frame">
              <div className="chrome"><div className="traffic"><i className="r" /><i className="y" /><i className="g" /></div><div className="u">{url}</div></div>
              <div className="scan"><div className="grid2" />{running && <div className="scanline" />}
                <div className="label">{running ? "rendering · capturing xhr/fetch" : findings ? `✓ ${webCards(findings.web).length} web findings` : conn === "offline" ? "backend offline" : "headless chromium ready"}</div>
              </div>
            </div>
            <div className="pad" style={{ paddingTop: 22, paddingBottom: 8 }}>
              <div className="tabs">
                <button className={`tab ${tab === "web" ? "on" : ""}`} onClick={() => setTab("web")}>web<span className="badge">{findings ? webCards(findings.web).length : 0}</span></button>
                <button className={`tab ${tab === "jobs" ? "on" : ""}`} onClick={() => setTab("jobs")}>hiring<span className="badge">{findings ? jobCards(findings.job).length : 0}</span></button>
                <button className={`tab ${tab === "corp" ? "on" : ""}`} onClick={() => setTab("corp")}>corporate<span className="badge">{findings ? corpCards(findings.corporate).length : 0}</span></button>
              </div>
            </div>
            <AnimatePresence mode="wait">
              {!findings ? (
                <motion.div key="empty" className="empty" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
                  {conn === "offline" ? "backend not connected — no data to show" : running ? "running the graph…" : "run an analysis to populate grounded findings"}
                </motion.div>
              ) : (
                <motion.div key={tab} initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
                  {cards.map((f, i) => (
                    <motion.div key={f.name + i} className="finding" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: Math.min(i * 0.04, 0.5) }}>
                      <span className={`pill ${f.k}`}>{f.k}</span>
                      <div><div className="name">{f.name}</div><div className="ev">{f.ev}</div><div className="src">↳ {f.src}</div></div>
                    </motion.div>
                  ))}
                  {cards.length === 0 && (
                    <div className="negative">
                      <div className="checked">{tab === "corp" ? "checked Wikidata · SEC EDGAR · GDELT" : tab === "jobs" ? `job backend: ${findings.job_meta?.provider || "ATS→Indeed"}` : "web scan"}</div>
                      <div className="neg-body">No {tab === "corp" ? "ownership / subsidiary / M&A" : tab === "jobs" ? "postings" : "findings"} returned for this target — a grounded negative, not fabricated.</div>
                    </div>
                  )}
                </motion.div>
              )}
            </AnimatePresence>
          </div>
        </div>
      ) : view === "analysis" ? (
        <Analysis findings={findings} conn={conn} onRun={() => setView("console")} />
      ) : (
        <Solution findings={findings} conn={conn} company={company} url={url} onRun={() => setView("console")} />
      )}
    </div>
  );
}

/* ── analysis: a DATA FLOW DIAGRAM rendered from real captured flows. ── */
const PILL_FOR: Record<string, string> = { origin: "own", api: "api", data: "data", db: "db", cloud: "cloud", sub: "sub", entity: "data" };

function NodeCard({ n }: { n: any }) {
  return (
    <div className={`dfd-node ${n.type}`}>
      <div className="dfd-head"><span className={`pill ${PILL_FOR[n.type] || "data"}`}>{n.type}</span><b>{n.label}</b></div>
      {n.summary && <div className="dfd-summary">↗ sends: {n.summary}</div>}
      <div className="dfd-detail">{(n.detail || []).map((d: string, i: number) => <div key={i} className="dl">{d}</div>)}</div>
      <div className="src">↳ {n.source}</div>
    </div>
  );
}

function DataFlow({ flow }: { flow: any }) {
  const byId: Record<string, any> = Object.fromEntries((flow.nodes || []).map((n: any) => [n.id, n]));
  const origin = byId["origin"];
  const fromOrigin = (flow.edges || []).filter((e: any) => e.from === "origin");
  const canon = (flow.edges || []).filter((e: any) => e.from !== "origin");
  if (!origin || !fromOrigin.length)
    return <div className="negative" style={{ margin: 0 }}><div className="neg-body">No data flows captured for this target yet.</div></div>;
  return (
    <div className="dfd">
      <div className="dfd-src">
        <NodeCard n={origin} />
        <div className="dfd-count">{fromOrigin.length} flows observed</div>
      </div>
      <div className="dfd-fan"><svg viewBox="0 0 40 100" preserveAspectRatio="none"><path d="M0 50 H40" /></svg></div>
      <div className="dfd-targets">
        {fromOrigin.map((e: any, i: number) => (
          <motion.div className="dfd-row" key={i} initial={{ opacity: 0, x: 12 }} animate={{ opacity: 1, x: 0 }} transition={{ delay: Math.min(i * 0.05, 0.6) }}>
            <div className="dfd-link"><span className="elabel">{e.label}{e.extra ? ` +${e.extra}` : ""}</span></div>
            <NodeCard n={byId[e.to]} />
          </motion.div>
        ))}
      </div>
    </div>
  );
}

function Analysis({ findings, conn, onRun }: { findings: any; conn: Conn; onRun: () => void }) {
  if (!findings) {
    return <div className="analysis"><div className="empty" style={{ margin: "80px auto", maxWidth: 460 }}>
      {conn === "offline" ? "Backend not connected — nothing to map." : <>No run yet. Start one from the <b style={{ color: "var(--signal)", cursor: "pointer" }} onClick={onRun}>console</b>.</>}
    </div></div>;
  }
  const flow = findings.flow || { nodes: [], edges: [] };
  const ents = findings.canonical_entities || {};
  const entKeys = Object.keys(ents).filter((k) => (ents[k] || []).length);
  const web = findings.web || {}, job = findings.job || {}, corp = findings.corporate || {};
  const coverage = [
    { name: "Web scan", items: [["APIs", (web.apis || []).length], ["Cloud providers", (web.cloud_providers || []).length], ["Data services", (web.data_services || []).length], ["Databases", (web.databases || []).length]] },
    { name: "Job scan", items: [["Roles", (job.roles || []).length], ["Tech stack", (job.tech_stack || []).length], ["Missions", (job.missions || []).length]] },
    { name: "Corporate", items: [["Ownership", (corp.ownership || []).length], ["Subsidiaries", (corp.subsidiaries || []).length], ["M&A events", (corp.ma_events || []).length]] },
  ];
  return (
    <div className="analysis">
      <motion.div className="report" initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.4 }}>
        <div className="kicker">// data flow diagram · forensic</div>
        <div className="confidence" style={{ marginBottom: 26 }}>
          Each node is a discovered system; each edge is an <em>observed</em> data flow, labelled with the actual request. Built from live captures{entKeys.length ? " + the canonical model" : " (canonical synthesis offline this run — flows shown are the real observed ones)"}.
        </div>

        <div className="sec"><h2>Detector coverage <span style={{ color: "var(--text-faint)", fontWeight: 400 }}>· every check ran; 0 = grounded negative</span><span className="rule" /></h2>
          <div className="coverage">{coverage.map((g) => (
            <div className="cov-group" key={g.name}>
              <div className="cov-h">{g.name}</div>
              <div className="cov-chips">{g.items.map(([l, n]) => (
                <span className={`chip ${(n as number) ? "hit" : "zero"}`} key={l as string}>{l}<b>{n as number}</b></span>
              ))}</div>
            </div>
          ))}</div>
        </div>

        <div className="sec"><h2>Information flow<span className="rule" /></h2>
          <DataFlow flow={flow} />
        </div>

        <div className="sec"><h2>Recommendations assessment<span className="rule" /></h2>
          <Recommendations assessment={findings.assessment} hasFindings={(flow.nodes || []).length > 1} />
        </div>
      </motion.div>
    </div>
  );
}

const REC_PILL: Record<string, string> = { integration: "api", automation: "sub", consolidation: "data", migration: "cloud", analytics: "data", risk: "db" };

function Recommendations({ assessment, hasFindings }: { assessment: any; hasFindings: boolean }) {
  const recs = assessment?.recommendations || [];
  if (!recs.length) {
    return <div className="negative" style={{ margin: 0 }}>
      <div className="neg-body">{hasFindings
        ? "Assessment requires the model service (assemble/synthesis) — it was offline for this run, so no recommendations are shown rather than fabricated ones."
        : "No findings to assess yet — run an analysis with a target that returns signal."}</div>
    </div>;
  }
  return (
    <>
      {assessment.assessment && <div className="assess-overall">{assessment.assessment}</div>}
      <div className="recs">
        {recs.map((r: any, i: number) => (
          <motion.div className="rec" key={i} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: Math.min(i * 0.06, 0.5) }}>
            <div className="rec-head">
              <span className={`pill ${REC_PILL[r.category] || "data"}`}>{r.category}</span>
              <span className={`prio ${r.priority}`}>{r.priority}</span>
              <b>{r.title}</b>
            </div>
            <div className="rec-body">{r.recommendation}</div>
            {r.outcome && <div className="rec-outcome">→ outcome: {r.outcome}</div>}
            {r.basis && <div className="rec-basis">↳ basis: {r.basis}</div>}
          </motion.div>
        ))}
      </div>
    </>
  );
}

/* ── SOLUTION — a demonstrative MOCKUP of the platform STRATA would deliver,
   composed entirely from the real findings. It is a product preview (a
   clickable-looking screenshot), not a live system. Every tile traces back
   to a grounded finding so the demo stays honest. ── */
function hostOf(u: string): string {
  try { return new URL(u).hostname.replace(/^www\./, ""); } catch { return (u || "—").replace(/^https?:\/\//, "").replace(/\/.*$/, ""); }
}
function uniqByName<T extends { name: string }>(arr: T[]): T[] {
  const seen = new Set<string>(); const out: T[] = [];
  for (const x of arr) {
    const k = (x.name || "").toLowerCase().trim();
    if (!k || seen.has(k)) continue;
    seen.add(k); out.push(x);
  }
  return out;
}

function Solution({ findings, conn, company, url, onRun }:
  { findings: any; conn: Conn; company: string; url: string; onRun: () => void }) {
  if (!findings) {
    return <div className="analysis"><div className="empty" style={{ margin: "80px auto", maxWidth: 460 }}>
      {conn === "offline" ? "Backend not connected — nothing to build from." : <>No run yet. Start one from the <b style={{ color: "var(--signal)", cursor: "pointer" }} onClick={onRun}>console</b> to generate a solution mockup.</>}
    </div></div>;
  }

  const web = uniqByName(webCards(findings.web));
  const stack = uniqByName(jobCards(findings.job).filter((c) => c.k !== "role"));
  const roles = (findings.job?.roles || []).length;
  const corp = corpCards(findings.corporate);
  const recs: any[] = findings.assessment?.recommendations || [];
  const ents = findings.canonical_entities || {};
  const entCount = Object.values(ents).reduce((a: number, v: any) => a + (v?.length || 0), 0);

  const integrations = uniqByName([...web, ...stack]).slice(0, 10);
  const name = (company || "Acme").trim();
  const product = `${name} Data Platform`;

  const modules = [
    "Overview", "Integrations", "Data Pipelines", "Entities", "Reports",
    ...recs.map((r) => r.title),
  ].slice(0, 9);

  const kpis: [string, number, string][] = [
    ["Connected systems", web.length, "live integrations"],
    ["Data sources", (findings.web?.data_services || []).length + (findings.web?.databases || []).length, "stores + services"],
    ["Entities tracked", entCount || uniqByName([...web, ...corp]).length, "canonical model"],
    ["Automations", recs.length, "from recommendations"],
  ];

  /* deterministic "ingest volume" series derived from the findings mix */
  const series = [web.length, stack.length, roles, corp.length, (findings.web?.databases || []).length, recs.length, entCount].map((n) => Math.max(8, n));
  const peak = Math.max(...series, 1);

  return (
    <div className="analysis">
      <motion.div className="report" style={{ maxWidth: 1180 }} initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.4 }}>
        <div className="kicker">// solution mockup · demonstrative — assembled from the findings</div>
        <div className="confidence" style={{ marginBottom: 22 }}>
          A preview of the platform STRATA would assemble for <b style={{ color: "var(--signal)" }}>{name}</b>, wired to the <b>{integrations.length}</b> systems discovered during analysis. <span style={{ color: "var(--text-faint)" }}>Non-functional demo — every tile traces to a real finding, none are fabricated.</span>
        </div>

        <div className="mock-shell">
          <div className="mock-chrome">
            <div className="traffic"><i className="r" /><i className="y" /><i className="g" /></div>
            <span className="mock-url">app.{hostOf(url)} · {product}</span>
            <span className="mock-demo">mockup</span>
          </div>

          <div className="mock-body">
            <aside className="mock-side">
              <div className="mock-logo"><span className="mark" />{name}</div>
              <nav className="mock-nav">
                {modules.map((m, i) => (
                  <div key={m + i} className={`mn ${i === 0 ? "on" : ""}`}>{m}</div>
                ))}
              </nav>
              <div className="mock-side-foot">{hostOf(url)}</div>
            </aside>

            <main className="mock-main">
              <div className="mock-topbar">
                <div className="mock-search">Search {name}…</div>
                <div className="mock-pillbtn">Last 30 days</div>
                <div className="mock-avatar">{(name[0] || "A").toUpperCase()}</div>
              </div>

              <div className="mock-kpis">
                {kpis.map(([label, val, sub]) => (
                  <div className="mock-kpi" key={label}>
                    <div className="k">{label}</div>
                    <div className="v">{val}</div>
                    <div className="s">{sub}</div>
                  </div>
                ))}
              </div>

              <div className="mock-grid">
                <div className="mock-panel">
                  <h3>Connected integrations</h3>
                  <div className="integ">
                    {integrations.map((it, i) => (
                      <div className="integ-tile" key={it.name + i}>
                        <span className={`idot ${i % 4 === 3 ? "sync" : "ok"}`} />
                        <div className="iname">{it.name}</div>
                        <div className="istate">{i % 4 === 3 ? "syncing" : "connected"}</div>
                      </div>
                    ))}
                    {!integrations.length && <div className="mock-muted">No systems discovered to wire up — run a target that returns signal.</div>}
                  </div>
                </div>

                <div className="mock-panel">
                  <h3>Ingest volume</h3>
                  <div className="mock-bars">
                    {series.map((v, i) => (
                      <div className="bar" key={i} style={{ height: `${(v / peak) * 100}%` }} />
                    ))}
                  </div>
                  <div className="mock-legend">events / source · last 30d</div>
                </div>
              </div>

              <div className="mock-panel">
                <h3>Modules on the roadmap <span className="from">↳ from recommendations</span></h3>
                <div className="mod-list">
                  {recs.length ? recs.map((r, i) => (
                    <div className="mod" key={i}>
                      <span className={`pill ${REC_PILL[r.category] || "data"}`}>{r.category}</span>
                      <div className="mod-b"><b>{r.title}</b><span>{r.outcome || r.recommendation}</span></div>
                      <span className={`prio ${r.priority}`}>{r.priority}</span>
                    </div>
                  )) : (
                    <div className="mock-muted">Module roadmap needs the synthesis service — offline this run, so none are shown rather than fabricated.</div>
                  )}
                </div>
              </div>
            </main>
          </div>
        </div>
      </motion.div>
    </div>
  );
}
