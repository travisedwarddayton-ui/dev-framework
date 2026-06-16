import { Fragment, useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";

/* product name — neutral, generalises to any company (swap freely) */
const NAME = "STRATA";

/* ── the 14 graph phases (mirrors framework_graph.PHASES) ── */
const PHASES = [
  ["capture", "ffmpeg + whisper"],
  ["web scan", "render DOM · capture APIs"],
  ["job scan", "roles · stack · mission"],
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
] as const;

type Status = "pending" | "active" | "done" | "blocked";
type View = "console" | "analysis";

/* ── real grounded findings from our live scans ── */
const WEB_FINDINGS = [
  { k: "api", name: "GoHighLevel / LeadConnector CRM", ev: "POST backend.leadconnectorhq.com/forms/form-survey-event → [200]", src: "DOM runtime capture (4 pages)" },
  { k: "api", name: "Google Analytics 4", ev: "POST region1.google-analytics.com/g/collect → [204]", src: "DOM runtime capture (2 pages)" },
  { k: "api", name: "WordPress REST API", ev: "https://vivogroup.net/wp-json/", src: "Link header · 29 pages" },
  { k: "data", name: "Google Tag Manager", ev: "www.googletagmanager.com", src: "asset host" },
  { k: "data", name: "Google Analytics", ev: "region1.google-analytics.com", src: "runtime request host" },
  { k: "cloud", name: "Fastly (CDN edge)", ev: "X-Served-By: cache-toj-leto2350055-TOJ", src: "response header" },
];
const JOB_FINDINGS = [
  { k: "role", name: "Technical Account Manager", ev: "Miami, FL · 1 posting", src: "Indeed search" },
  { k: "role", name: "Senior Manager, SOC Operations", ev: "Miami, FL · 1 posting", src: "Indeed search" },
  { k: "role", name: "Account Manager", ev: "Norwalk, CT · Miami, FL · 2 postings", src: "Indeed search" },
];
/* corporate graph — for vivogroup this is a grounded NEGATIVE (private SMB).
   The engine validated rich results on notable entities (e.g. Salesforce →
   Heroku/Tableau/MuleSoft + 10 SEC 8-Ks), but reports honestly per-target. */
const CORP = {
  checked: ["Wikidata", "SEC EDGAR (8-K)", "GDELT M&A news"],
  findings: [] as { k: string; name: string; ev: string; src: string }[],
  note: "No parent, subsidiary, or M&A event found. “Vivo Group” resolves to no Wikidata entity and no SEC filer — consistent with a private firm. Recorded as a grounded negative, not a gap.",
};

/* ── synthesized technical analysis (assembled from the findings above;
   the backend's "assemble canonical model" + dossier LLM synthesis populates
   this for real — shown here as a faithful synthesis of what we observed) ── */
const SYNTH = {
  target: "vivogroup.net",
  thesis: ["A ", "marketing-led lead-capture stack", ": a WordPress content front feeding GoHighLevel as the lead system-of-record, with GA4 analytics over a Fastly edge — the data universe lives in third-party SaaS, not in-house systems."],
  confidence: { level: "Medium", basis: "47 runtime requests across 4 rendered pages, TLS + DNS, 29 Link-header pages; no discovery-call transcript yet" },
  universe: [
    { cat: "Systems", items: ["WordPress CMS", "GoHighLevel / LeadConnector", "Google Analytics 4"] },
    { cat: "Data sources", items: ["Web lead forms", "Site content / listings"] },
    { cat: "Information products", items: ["Lead records", "Attribution / session data", "Pageview analytics"] },
    { cat: "Consumers", items: ["Sales (via GHL CRM)", "Marketing dashboards"] },
    { cat: "Controls", items: ["__none observed"] },
  ],
  chain: [
    { n: "01", t: "Visitor", d: "lands on WordPress page (Fastly edge)" },
    { n: "02", t: "Lead form", d: "form-survey-event → GoHighLevel" },
    { n: "03", t: "CRM record", d: "LeadConnector stores + attributes" },
    { n: "04", t: "Follow-up", d: "attribution_service → sales" },
    { n: "05", t: "Analytics", d: "GTM → GA4 /collect" },
  ],
  inventory: [
    { layer: "Front-end", val: "WordPress, jQuery, FontAwesome, Vimeo" },
    { layer: "CRM / mktg", val: "GoHighLevel (LeadConnector)" },
    { layer: "Analytics", val: "GA4 + Google Tag Manager" },
    { layer: "Edge / CDN", val: "Fastly" },
    { layer: "TLS", val: "Let's Encrypt (DV)" },
    { layer: "Hosting", val: "159.65.169.224", q: "DigitalOcean range — unverified (no ASN map)" },
  ],
  observations: [
    { tag: "INTEGRATION", h: "Lead data is locked in GoHighLevel", b: "The system-of-record for leads is a third-party SaaS CRM. Any analytics/automation requirement implies an integration against the LeadConnector API — there is no in-house datastore to query." },
    { tag: "GAP", h: "No managed database or warehouse observed", b: "No DBaaS host, connection string, or data-warehouse endpoint surfaced. Reporting beyond GA4 would require a consolidation layer that does not currently exist." },
    { tag: "GOVERNANCE", h: "Lead PII flows to multiple third parties", b: "Form submissions reach GoHighLevel and analytics reach Google. A data-governance / consent requirement (who holds lead PII, retention) is implied." },
  ],
};

function Icon({ d }: { d: string }) {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round"><path d={d} /></svg>
  );
}
const I = {
  globe: "M12 2a10 10 0 100 20 10 10 0 000-20zM2 12h20M12 2c2.5 2.7 4 6.3 4 10s-1.5 7.3-4 10c-2.5-2.7-4-6.3-4-10s1.5-7.3 4-10z",
  building: "M3 21h18M5 21V5a2 2 0 012-2h6a2 2 0 012 2v16M9 7h2M9 11h2M9 15h2M17 21V11h2a2 2 0 012 2v8",
  film: "M4 3h16v18H4zM4 8h16M4 16h16M9 3v18M15 3v18",
  bolt: "M13 2L3 14h7l-1 8 10-12h-7l1-8z",
  arrow: "M5 12h14M13 6l6 6-6 6",
};

export default function App() {
  const [view, setView] = useState<View>("console");
  const [url, setUrl] = useState("https://vivogroup.net/");
  const [company, setCompany] = useState("Vivo Group");
  const [running, setRunning] = useState(false);
  const [statuses, setStatuses] = useState<Status[]>(PHASES.map(() => "pending"));
  const [tab, setTab] = useState<"web" | "jobs" | "corp">("web");
  const [revealed, setRevealed] = useState(false);
  const timers = useRef<number[]>([]);

  const doneCount = statuses.filter((s) => s === "done").length;
  const progress = (doneCount / PHASES.length) * 100;

  function run() {
    timers.current.forEach(clearTimeout);
    setRunning(true); setRevealed(false); setView("console");
    setStatuses(PHASES.map(() => "pending"));
    let t = 0;
    PHASES.forEach((_, i) => {
      const dwell = i <= 2 ? 900 : 380;
      timers.current.push(window.setTimeout(() => setStatuses((s) => s.map((v, j) => (j === i ? "active" : v))), t));
      t += dwell;
      timers.current.push(window.setTimeout(() => setStatuses((s) => s.map((v, j) => (j === i ? "done" : v))), t));
      if (i === 1) timers.current.push(window.setTimeout(() => setRevealed(true), t));
    });
    timers.current.push(window.setTimeout(() => setRunning(false), t + 200));
  }
  useEffect(() => () => timers.current.forEach(clearTimeout), []);

  const findings = tab === "web" ? WEB_FINDINGS : tab === "jobs" ? JOB_FINDINGS : CORP.findings;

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
          <span className="led" style={{ background: running ? "var(--amber)" : "var(--signal)" }} />
          {running ? `running · ${doneCount}/14` : revealed ? "analysis complete" : "idle · deathstar"}
        </div>
      </div>

      {view === "console" ? (
        <div className="stage">
          {/* col 1: launcher */}
          <div className="col">
            <div className="pad hero">
              <div className="eyebrow">// new analysis</div>
              <h1>Map a company's <em>data universe</em>.</h1>
              <p>Point it at a site. It renders the DOM, captures live APIs, reads the hiring signal, and assembles the requirements.</p>
              <div className="field"><label>Website</label><div className="wrap"><Icon d={I.globe} /><input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://acme.com" /></div></div>
              <div className="field"><label>Company</label><div className="wrap"><Icon d={I.building} /><input value={company} onChange={(e) => setCompany(e.target.value)} placeholder="Acme Inc." /></div></div>
              <div className="field"><label>Discovery call <span style={{ color: "var(--text-faint)" }}>(optional)</span></label><div className="dropzone"><Icon d={I.film} /> drop a recording — or skip</div></div>
              <button className="run" onClick={run} disabled={running}>{running ? <><span className="spin" /> driving the DOM…</> : <><Icon d={I.bolt} /> Run analysis</>}</button>
              <div className="meta-row">
                <div className="m"><div className="k">phases</div><div className="v">14</div></div>
                <div className="m"><div className="k">findings</div><div className="v">{revealed ? WEB_FINDINGS.length + JOB_FINDINGS.length : "—"}</div></div>
                <div className="m"><div className="k">engine</div><div className="v" style={{ fontSize: 15, fontFamily: "var(--font-mono)", color: "var(--signal)" }}>4090</div></div>
              </div>
            </div>
          </div>
          {/* col 2: pipeline */}
          <div className="col">
            <div className="pad">
              <div className="eyebrow">// langgraph · live</div>
              <div className="rail">
                <div className="rail-line"><div className="fill" style={{ height: `${progress}%` }} /></div>
                {PHASES.map(([name, sub], i) => (
                  <div key={name} className={`node ${statuses[i]}`}>
                    <div className="dot">{statuses[i] === "done" ? "✓" : String(i + 1).padStart(2, "0")}</div>
                    <div className="body"><div className="name">{name}</div><div className="sub">{sub}</div></div>
                  </div>
                ))}
              </div>
            </div>
          </div>
          {/* col 3: preview + outputs */}
          <div className="col">
            <div className="pad" style={{ paddingBottom: 8 }}><div className="eyebrow">// watch it drive the dom</div></div>
            <div className="preview-frame">
              <div className="chrome"><div className="traffic"><i className="r" /><i className="y" /><i className="g" /></div><div className="u">{url}</div></div>
              <div className="scan"><div className="grid2" />{running && <div className="scanline" />}<div className="label">{running ? "rendering · capturing xhr/fetch" : revealed ? "✓ 47 runtime requests captured" : "headless chromium ready"}</div></div>
            </div>
            <div className="pad" style={{ paddingTop: 22, paddingBottom: 8 }}>
              <div className="tabs">
                <button className={`tab ${tab === "web" ? "on" : ""}`} onClick={() => setTab("web")}>web<span className="badge">{WEB_FINDINGS.length}</span></button>
                <button className={`tab ${tab === "jobs" ? "on" : ""}`} onClick={() => setTab("jobs")}>hiring<span className="badge">{JOB_FINDINGS.length}</span></button>
                <button className={`tab ${tab === "corp" ? "on" : ""}`} onClick={() => setTab("corp")}>corporate<span className="badge">{CORP.findings.length}</span></button>
              </div>
            </div>
            <AnimatePresence mode="wait">
              {!revealed ? (
                <motion.div key="empty" className="empty" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>run an analysis to populate grounded findings</motion.div>
              ) : (
                <motion.div key={tab} initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
                  {findings.map((f, i) => (
                    <motion.div key={f.name} className="finding" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: i * 0.06 }}>
                      <span className={`pill ${f.k}`}>{f.k}</span>
                      <div><div className="name">{f.name}</div><div className="ev">{f.ev}</div><div className="src">↳ {f.src}</div></div>
                    </motion.div>
                  ))}
                  {tab === "corp" && findings.length === 0 && (
                    <div className="negative">
                      <div className="checked">checked&nbsp;<b>{CORP.checked.join(" · ")}</b></div>
                      <div className="neg-body">{CORP.note}</div>
                    </div>
                  )}
                </motion.div>
              )}
            </AnimatePresence>
          </div>
        </div>
      ) : (
        <Analysis revealed={revealed} onRun={() => setView("console")} />
      )}
    </div>
  );
}

/* ── synthesized technical analysis page ── */
function Analysis({ revealed, onRun }: { revealed: boolean; onRun: () => void }) {
  if (!revealed) {
    return (
      <div className="analysis">
        <div className="empty" style={{ margin: "80px auto", maxWidth: 460 }}>
          No synthesis yet. Run an analysis from the <b style={{ color: "var(--signal)" }} onClick={onRun} role="button">console</b> — the engine assembles this once the canonical model is built.
        </div>
      </div>
    );
  }
  return (
    <div className="analysis">
      <motion.div className="report" initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.5 }}>
        <div className="kicker">// synthesized technical analysis · <span className="tgt">{SYNTH.target}</span></div>
        <h1 className="thesis">{SYNTH.thesis[0]}<em>{SYNTH.thesis[1]}</em>{SYNTH.thesis[2]}</h1>
        <div className="confidence">confidence <b>{SYNTH.confidence.level}</b> — {SYNTH.confidence.basis}</div>

        <div className="sec">
          <h2>Data universe<span className="rule" /></h2>
          <div className="universe">
            {SYNTH.universe.map((u) => (
              <div className="ent" key={u.cat}>
                <div className="cat">{u.cat}</div>
                <ul>{u.items.map((it) => it.startsWith("__")
                  ? <li className="gap" key={it}>{it.slice(2)}</li>
                  : <li key={it}>{it}</li>)}</ul>
              </div>
            ))}
          </div>
        </div>

        <div className="sec">
          <h2>Information supply chain<span className="rule" /></h2>
          <div className="chain">
            {SYNTH.chain.map((s, i) => (
              <Fragment key={s.t}>
                <div className="step"><div className="n">{s.n}</div><div className="t">{s.t}</div><div className="d">{s.d}</div></div>
                {i < SYNTH.chain.length - 1 && <div className="arrow"><Icon d={I.arrow} /></div>}
              </Fragment>
            ))}
          </div>
        </div>

        <div className="sec">
          <h2>Technology inventory<span className="rule" /></h2>
          <div className="inv">
            {SYNTH.inventory.map((r) => (
              <div className="row" key={r.layer}><span className="layer">{r.layer}</span><span className="val">{r.val}{r.q && <> <span className="q">· {r.q}</span></>}</span></div>
            ))}
          </div>
        </div>

        <div className="sec">
          <h2>Corporate graph &amp; M&amp;A<span className="rule" /></h2>
          <div className="negative" style={{ margin: 0 }}>
            <div className="checked">checked&nbsp;<b>{CORP.checked.join(" · ")}</b></div>
            <div className="neg-body">{CORP.note} Each subsidiary or acquisition the engine finds becomes a <em style={{ color: "var(--signal)", fontStyle: "normal" }}>new scan target</em> — its own data universe — so the surface expands automatically for companies that have one.</div>
          </div>
        </div>

        <div className="sec">
          <h2>Derived observations<span className="rule" /></h2>
          <div className="obs">
            {SYNTH.observations.map((o) => (
              <div className="ob" key={o.h}><div className="tag">{o.tag}</div><div><div className="h">{o.h}</div><div className="b">{o.b}</div></div></div>
            ))}
          </div>
        </div>
      </motion.div>
    </div>
  );
}
