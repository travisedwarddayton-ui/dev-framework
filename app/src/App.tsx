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
  const [view, setView] = useState<"console" | "analysis">("console");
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
      ) : (
        <Analysis findings={findings} conn={conn} onRun={() => setView("console")} />
      )}
    </div>
  );
}

/* ── analysis: rendered ONLY from real backend state. No fabricated prose. ── */
function Analysis({ findings, conn, onRun }: { findings: any; conn: Conn; onRun: () => void }) {
  if (!findings) {
    return <div className="analysis"><div className="empty" style={{ margin: "80px auto", maxWidth: 460 }}>
      {conn === "offline" ? "Backend not connected — nothing to synthesize." : <>No run yet. Start one from the <b style={{ color: "var(--signal)", cursor: "pointer" }} onClick={onRun}>console</b>.</>}
    </div></div>;
  }
  const ents = findings.canonical_entities || {};
  const entKeys = Object.keys(ents).filter((k) => (ents[k] || []).length);
  const chain = findings.supply_chain || [];
  const inv = [
    ...webCards(findings.web).map((f) => ({ layer: f.k, val: f.name })),
    ...jobCards(findings.job).filter((c) => c.k !== "role").map((f) => ({ layer: "jd-tech", val: f.name })),
  ];
  const corp = corpCards(findings.corporate);
  const synthOffline = entKeys.length === 0;

  return (
    <div className="analysis">
      <motion.div className="report" initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.4 }}>
        <div className="kicker">// synthesized technical analysis</div>
        <div className="confidence" style={{ marginBottom: 30 }}>
          {synthOffline ? <>Canonical synthesis (assemble-canonical-model) <b>did not run</b> — the model service was offline this run. Showing the <em>real evidence rollup</em> below; no thesis is fabricated.</>
            : <>Synthesized from the live canonical model.</>}
        </div>

        {entKeys.length > 0 && (
          <div className="sec"><h2>Data universe<span className="rule" /></h2>
            <div className="universe">{entKeys.map((k) => (
              <div className="ent" key={k}><div className="cat">{k}</div><ul>{(ents[k] || []).slice(0, 6).map((it: any, i: number) => <li key={i}>{it.name || String(it)}</li>)}</ul></div>
            ))}</div>
          </div>
        )}

        {chain.length > 0 && (
          <div className="sec"><h2>Information supply chain<span className="rule" /></h2>
            <div className="chain">{chain.slice(0, 6).map((s: any, i: number) => (
              <Fragment key={i}><div className="step"><div className="t">{s.from} → {s.to}</div><div className="d">{s.data}</div></div>{i < Math.min(chain.length, 6) - 1 && <div className="arrow"><Icon d={I.arrow} /></div>}</Fragment>
            ))}</div>
          </div>
        )}

        <div className="sec"><h2>Technology inventory <span style={{ color: "var(--text-faint)", fontWeight: 400 }}>· {inv.length} real findings</span><span className="rule" /></h2>
          {inv.length ? <div className="inv">{inv.map((r, i) => <div className="row" key={i}><span className="layer">{r.layer}</span><span className="val">{r.val}</span></div>)}</div>
            : <div className="negative" style={{ margin: 0 }}><div className="neg-body">No technology findings captured.</div></div>}
        </div>

        <div className="sec"><h2>Corporate graph &amp; M&amp;A<span className="rule" /></h2>
          {corp.length ? <div className="inv">{corp.map((c, i) => <div className="row" key={i}><span className="layer">{c.k}</span><span className="val">{c.name} <span style={{ color: "var(--text-faint)" }}>· {c.src}</span></span></div>)}</div>
            : <div className="negative" style={{ margin: 0 }}><div className="checked">checked Wikidata · SEC EDGAR · GDELT</div><div className="neg-body">No parent, subsidiary, or M&amp;A event found — a grounded negative. Each one found becomes a new scan target.</div></div>}
        </div>
      </motion.div>
    </div>
  );
}
