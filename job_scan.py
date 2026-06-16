"""job_scan — discover what a company is hiring for and mine the postings for
technical signal: roles, tech stacks, and the mission of each position.

HARNESS (Axiom I): pure functions called from the `job scan` phase nodes. Like
web_scan, API/job content is read from the RENDERED DOM (Playwright executes JS)
— Indeed's results are JS-rendered. Every finding is grounded: it carries the
quoted text it was derived from and the posting it came from; nothing invented.

Reality (validated live): Indeed runs DataDome + Cloudflare bot defense. The
`/jobs?q=` search path often serves a headless browser; `/cmp/` company pages are
usually challenged. So this fails GRACEFULLY — a challenge yields `blocked=True`
and zero postings, never fabricated data. `BACKEND` is pluggable so a paid jobs
API (SerpApi / Apify / Bright Data) can drop in later without touching the graph.

Reuses web_scan for config + SSRF validation. Stdlib + playwright only.
"""
from __future__ import annotations

import os
import re
from urllib.parse import quote_plus, urlsplit

import web_scan


JOBS_BACKEND = os.environ.get("JOBS_BACKEND", "indeed")     # pluggable backend id
INDEED_DOMAIN = os.environ.get("INDEED_DOMAIN", "www.indeed.com")
_BLOCK_MARKERS = ("just a moment", "verify you are human", "additional verification",
                  "unusual traffic", "px-captcha", "are you a robot", "/challenge-platform")

# Generic technology taxonomy — broad, no per-company hardcoding. Category drives
# which canonical bucket the finding maps to. Ambiguous short tokens (Go, R, C)
# use disambiguated forms to avoid false positives.
SKILLS = {
    "language": ["Python", "Java", "JavaScript", "TypeScript", "Golang", "Ruby",
                 "PHP", "C#", "C++", "Scala", "Rust", "Kotlin", "Swift", "Elixir"],
    "framework": ["React", "Angular", "Vue", "Node.js", "Django", "Flask",
                  "FastAPI", "Spring", "Rails", ".NET", "Laravel", "Next.js",
                  "Express", "Svelte"],
    "cloud": ["AWS", "Amazon Web Services", "Azure", "GCP", "Google Cloud",
              "DigitalOcean", "Heroku", "Cloudflare", "Vercel", "Netlify"],
    "data_infra": ["Kubernetes", "Docker", "Terraform", "Kafka", "Spark",
                   "Airflow", "Snowflake", "Databricks", "dbt", "Hadoop", "Flink",
                   "RabbitMQ", "Jenkins", "GitLab CI", "GitHub Actions", "Ansible"],
    "database": ["PostgreSQL", "Postgres", "MySQL", "MongoDB", "Redis",
                 "Elasticsearch", "DynamoDB", "Cassandra", "Oracle", "SQL Server",
                 "BigQuery", "Redshift", "SQLite", "MariaDB", "Neo4j", "Firestore"],
    "ml_data": ["TensorFlow", "PyTorch", "scikit-learn", "pandas", "NumPy",
                "Spark MLlib", "Hugging Face", "LangChain"],
    "tool": ["Git", "Tableau", "Power BI", "Looker", "Salesforce", "HubSpot",
             "Segment", "Snowplow", "Jira", "GraphQL", "REST API", "gRPC"],
}


def _skill_patterns():
    pats = []
    for cat, names in SKILLS.items():
        for n in names:
            pats.append((cat, n, re.compile(r"(?<![\w.])" + re.escape(n) + r"(?![\w])",
                                            re.I)))
    return pats


_SKILL_PATS = _skill_patterns()


def derive_company(url: str, web_observations: dict) -> str:
    """Best-effort company identity, grounded in scan evidence: prefer the TLS
    cert subject org, else the registrable domain name. Returns '' if unknown."""
    obs = web_observations or {}
    org = (obs.get("tls", {}).get("subject") or {}).get("organizationName")
    if org and "cloudflare" not in org.lower():
        return org
    host = ""
    src = url or obs.get("start_url") or ""
    if src:
        host = urlsplit(src if "://" in src else "https://" + src).netloc.split(":")[0]
        host = host[4:] if host.startswith("www.") else host
    if not host:
        return ""
    parts = host.split(".")
    return parts[-2] if len(parts) >= 2 else parts[0]


# ── rendering / search ───────────────────────────────────────────────────────
def _is_blocked(title: str, body: str, n_cards: int) -> bool:
    low = (title + " " + body).lower()
    return n_cards == 0 and any(m in low for m in _BLOCK_MARKERS)


# JS run in-page to pull job cards robustly across Indeed's shifting markup.
_CARD_JS = r"""
() => {
  const sel = '.job_seen_beacon, [data-testid="slider_item"], .jobsearch-SerpJobCard, .cardOutline';
  const q = (el, s) => { const n = el.querySelector(s); return n ? n.innerText.trim() : ''; };
  const out = [];
  document.querySelectorAll(sel).forEach(el => {
    const title = q(el, 'h2 a span, h2.jobTitle span, a.jcs-JobTitle span, h2 span[title]');
    const a = el.querySelector('h2 a, a.jcs-JobTitle');
    out.push({
      role: title,
      company: q(el, '[data-testid="company-name"], .companyName, span.css-1h7lukg'),
      location: q(el, '[data-testid="text-location"], .companyLocation'),
      snippet: q(el, '.job-snippet, [data-testid="jobsnippet_footer"], .css-9446fg'),
      url: a ? a.href : ''
    });
  });
  return out;
}
"""


# Indeed embeds a structured job-cards model in-page — far more reliable than
# scraping CSS. Read it straight off the window object; fall back to DOM scrape.
_MOSAIC_JS = r"""
() => { try {
  return window.mosaic.providerData['mosaic-provider-jobcards']
    .metaData.mosaicProviderJobCardsModel.results.map(r => ({
      role: r.title, company: r.company || '',
      location: r.formattedLocation || (r.jobLocationCity || ''),
      snippet: (r.snippet || '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim(),
      jobkey: r.jobkey || ''
    }));
} catch (e) { return null; } }
"""

_TAG_RE = re.compile(r"<[^>]+>")


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip()


def search(company: str, cfg: dict, max_postings: int) -> dict:
    """Render the Indeed search for `company`, return parsed postings (best-effort
    full descriptions; falls back to the search snippet when detail pages are
    challenged). Pluggable: only the `indeed` backend is wired today."""
    if JOBS_BACKEND != "indeed":
        return {"backend": JOBS_BACKEND, "blocked": False, "error":
                f"backend '{JOBS_BACKEND}' not implemented", "postings": []}
    from playwright.sync_api import sync_playwright

    q = quote_plus(f'"{company}"')
    search_url = f"https://{INDEED_DOMAIN}/jobs?q={q}"
    result = {"backend": "indeed", "search_url": search_url, "company": company,
              "blocked": False, "postings": [], "error": None}
    with sync_playwright() as pw:
        b = pw.chromium.launch(headless=True,
                               args=["--no-sandbox", "--disable-dev-shm-usage"])
        ctx = b.new_context(ignore_https_errors=cfg["ignore_https_errors"],
                            user_agent=cfg["user_agent"])
        try:
            pg = ctx.new_page()
            pg.goto(search_url, wait_until="domcontentloaded",
                    timeout=cfg["nav_timeout_ms"])
            pg.wait_for_timeout(cfg["settle_ms"])
            cards = pg.evaluate(_MOSAIC_JS)                  # structured first
            if not cards:                                    # fall back to DOM
                cards = [{"role": _norm(c.get("role")), "company": _norm(c.get("company")),
                          "location": _norm(c.get("location")),
                          "snippet": _norm(_TAG_RE.sub(" ", c.get("snippet", ""))),
                          "jobkey": ""} for c in (pg.evaluate(_CARD_JS) or [])]
            if _is_blocked(pg.title(), pg.content()[:5000], len(cards or [])):
                result["blocked"] = True
                pg.close(); b.close()
                return result
            # dedup by jobkey|role|location; loose company match (Indeed mixes in
            # related/sponsored cards, so only drop clear mismatches)
            cl = company.lower()
            seen, kept = set(), []
            for c in (cards or []):
                if not c.get("role"):
                    continue
                key = c.get("jobkey") or f"{c['role']}|{c.get('location')}"
                if key in seen:
                    continue
                seen.add(key)
                comp = (c.get("company") or "").lower()
                if comp and cl not in comp and comp not in cl:
                    continue
                kept.append(c)
                if len(kept) >= max_postings:
                    break
            pg.close()
            for c in kept:
                url = (f"https://{INDEED_DOMAIN}/viewjob?jk={c['jobkey']}"
                       if c.get("jobkey") else c.get("url", ""))
                desc = _fetch_description(ctx, url, cfg) if url else ""
                c["url"] = url
                c["description"] = desc or c.get("snippet", "")
                c["description_blocked"] = (desc is None)
                result["postings"].append(c)
        except Exception as e:
            result["error"] = str(e).splitlines()[0][:140]
        finally:
            b.close()
    return result


def _fetch_description(ctx, url: str, cfg: dict):
    """Render one posting and return the full JD text. None if blocked/failed."""
    norm, err = web_scan.validate_url(url, cfg["allow_private"])
    if err:
        return None
    pg = ctx.new_page()
    try:
        pg.goto(norm, wait_until="domcontentloaded", timeout=cfg["nav_timeout_ms"])
        pg.wait_for_timeout(1200)
        node = pg.query_selector("#jobDescriptionText, .jobsearch-JobComponent-description")
        if node:
            return node.inner_text().strip()
        if any(m in pg.title().lower() for m in _BLOCK_MARKERS):
            return None
        return ""
    except Exception:
        return None
    finally:
        pg.close()


# ── detectors (grounded extraction over postings) ───────────────────────────
def _ground(text: str, m: re.Match, width: int = 60) -> str:
    s = max(0, m.start() - width); e = min(len(text), m.end() + width)
    return ("…" if s else "") + text[s:e].replace("\n", " ").strip() + ("…" if e < len(text) else "")


def extract_roles(postings: list) -> list:
    """The roles the company is hiring for — one grounded finding per distinct
    title (with location + how many postings)."""
    seen = {}
    for p in postings:
        role = (p.get("role") or "").strip()
        if not role:
            continue
        rec = seen.setdefault(role.lower(), {"role": role, "locations": set(), "n": 0})
        rec["n"] += 1
        if p.get("location"):
            rec["locations"].add(p["location"])
    return [{"role": r["role"], "evidence": f"{r['n']} posting(s)" +
             (f"; {', '.join(sorted(r['locations']))[:80]}" if r["locations"] else ""),
             "source": "Indeed search"} for r in seen.values()]


def extract_tech_stack(postings: list) -> list:
    """Technologies named in the job descriptions — grounded to the quoted JD
    line and the posting. Deduped by tech, keeping one example + the category."""
    seen = {}
    for p in postings:
        text = (p.get("description") or "") + "\n" + (p.get("snippet") or "")
        if not text.strip():
            continue
        for cat, name, pat in _SKILL_PATS:
            m = pat.search(text)
            if m and name.lower() not in seen:
                seen[name.lower()] = {"tech": name, "category": cat,
                                      "evidence": _ground(text, m),
                                      "source": (p.get("role") or "posting")[:60]}
    return list(seen.values())


def extract_position_mission(postings: list) -> list:
    """The mission/intent of each role — the JD's lead summary plus any explicit
    'you will / responsible for / mission' sentences. Grounded (quoted)."""
    out = []
    for p in postings:
        desc = (p.get("description") or p.get("snippet") or "").strip()
        role = (p.get("role") or "role").strip()
        if not desc:
            continue
        lead = re.split(r"(?<=[.!?])\s+", desc)
        summary = " ".join(lead[:2]).strip()
        mission_sents = [s.strip() for s in lead
                         if re.search(r"\b(you will|responsible for|mission|impact|"
                                      r"our team|drive|own|build)\b", s, re.I)][:3]
        text = " ".join([summary] + mission_sents)[:600]
        if text.strip():
            out.append({"role": role, "evidence": text,
                        "source": p.get("url") or "Indeed posting"})
    return out
