"""corporate_scan — the M&A / corporate-graph surface.

Mergers, acquisitions and ownership are dense requirements signal (system
integration, data migration, consolidation) AND a surface expander: every
parent / subsidiary / acquired entity is itself a new company to scan. This
module discovers that corporate graph from FREE, AUTHORITATIVE sources and
returns grounded findings — nothing invented.

Sources (each best-effort, never raises):
  • Wikidata SPARQL  — structured ownership: parent (P749), owned-by (P127),
    subsidiary (P355), owner-of (P1830), + official site (P856) of each related
    entity → those become new scan targets.
  • GDELT 2.0 Doc API — recent M&A news mentions (acquire / merger / acquisition).
  • SEC EDGAR full-text — 8-K (completed acquisitions) for US public companies.

HARNESS (Axiom I): pure functions called from the `corporate scan` phase nodes.
Stdlib only (urllib). Pluggable: add Crunchbase/PitchBook as another source.
"""
from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request
from urllib.parse import urlsplit

# Wikidata/SEC etiquette: identify the client. Override with a contact address.
CORP_UA = os.environ.get(
    "CORP_USER_AGENT",
    "strata-corporate-scan/1.0 (requirements-analysis; +https://realtimedata.ai)")
WIKIDATA_SPARQL = "https://query.wikidata.org/sparql"
WIKIDATA_API = "https://www.wikidata.org/w/api.php"
GDELT_DOC = "https://api.gdeltproject.org/api/v2/doc/doc"
EDGAR_FTS = "https://efts.sec.gov/LATEST/search-index"


def _get_json(url: str, timeout: float, accept: str = "application/json") -> dict | list | None:
    req = urllib.request.Request(url, headers={"User-Agent": CORP_UA, "Accept": accept})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        return None


# ── Wikidata: resolve entity, then its ownership graph ──────────────────────
def _wikidata_qid(company: str, timeout: float) -> tuple:
    q = urllib.parse.urlencode({"action": "wbsearchentities", "search": company,
                                "language": "en", "format": "json", "type": "item",
                                "limit": 1})
    data = _get_json(f"{WIKIDATA_API}?{q}", timeout)
    hits = (data or {}).get("search") or []
    if not hits:
        return None, None
    return hits[0]["id"], hits[0].get("label")


# P749 parent · P127 owned-by · P355 subsidiary · P1830 owner-of · P856 website
_REL = {"P749": "parent", "P127": "owned_by", "P355": "subsidiary", "P1830": "owner_of"}


def _wd_entities(ids: list, props: str, timeout: float) -> dict:
    q = urllib.parse.urlencode({"action": "wbgetentities", "ids": "|".join(ids[:50]),
                                "props": props, "languages": "en", "format": "json"})
    return (_get_json(f"{WIKIDATA_API}?{q}", timeout) or {}).get("entities", {}) or {}


def wikidata_graph(company: str, timeout: float) -> dict:
    """Ownership graph via the stable wbgetentities REST API (the WDQS SPARQL
    endpoint is heavily rate-limited). Resolves entity → its parent/owner/
    subsidiary claims → batch-resolves those entities' labels + official sites."""
    qid, label = _wikidata_qid(company, timeout)
    if not qid:
        return {"qid": None, "relations": []}
    claims = (_wd_entities([qid], "claims", timeout).get(qid, {}) or {}).get("claims", {})
    ref = {}                                          # related QID -> relation
    for pid, rel in _REL.items():
        for c in claims.get(pid, []) or []:
            try:
                ref.setdefault(c["mainsnak"]["datavalue"]["value"]["id"], rel)
            except (KeyError, TypeError):
                pass
    rels = []
    if ref:
        ents = _wd_entities(list(ref), "labels|claims", timeout)
        for oid, rel in ref.items():
            e = ents.get(oid, {})
            name = (e.get("labels", {}).get("en", {}) or {}).get("value")
            site = ""
            for c in (e.get("claims", {}).get("P856", []) or []):
                try:
                    site = c["mainsnak"]["datavalue"]["value"]; break
                except (KeyError, TypeError):
                    pass
            if name:
                rels.append({"rel": rel, "name": name, "website": site})
    return {"qid": qid, "label": label, "relations": rels}


# ── GDELT: recent M&A news ──────────────────────────────────────────────────
def gdelt_news(company: str, timeout: float, maxrecords: int = 25) -> list:
    query = f'"{company}" (acquire OR acquires OR acquisition OR merger OR merges OR "acquired by")'
    q = urllib.parse.urlencode({"query": query, "mode": "artlist", "format": "json",
                                "maxrecords": maxrecords, "sort": "datedesc"})
    data = _get_json(f"{GDELT_DOC}?{q}", timeout)
    # GDELT loosens phrase matching, so an ambiguous name ("Vivo Group") pulls
    # unrelated entities ("Vivo Energy"). Keep only articles that actually name
    # the company — precision over recall, so we never attribute M&A wrongly.
    cl = company.lower()
    out = []
    for a in ((data or {}).get("articles") or []):
        title = a.get("title", "").strip()
        if cl not in (title + " " + a.get("url", "")).lower():
            continue
        out.append({"title": title, "url": a.get("url", ""),
                    "domain": a.get("domain", ""), "date": a.get("seendate", "")[:8]})
    return out


# ── SEC EDGAR full-text (public companies) ──────────────────────────────────
def edgar_8k(company: str, timeout: float) -> list:
    q = urllib.parse.urlencode({"q": f'"{company}"', "forms": "8-K"})
    data = _get_json(f"{EDGAR_FTS}?{q}", timeout)
    out = []
    for h in ((data or {}).get("hits", {}).get("hits") or [])[:10]:
        s = h.get("_source", {})
        names = s.get("display_names") or []
        out.append({"form": s.get("form", "8-K"),
                    "filer": names[0] if names else "",
                    "date": s.get("file_date", ""),
                    "adsh": h.get("_id", "")})
    return out


# ── aggregate ───────────────────────────────────────────────────────────────
def search(company: str, cfg: dict) -> dict:
    t = cfg.get("timeout", 12)
    result = {"company": company, "wikidata": {"relations": []}, "news": [],
              "filings": [], "error": None}
    try:
        result["wikidata"] = wikidata_graph(company, t)
        result["news"] = gdelt_news(company, t)
        result["filings"] = edgar_8k(company, t)
    except Exception as e:
        result["error"] = str(e)[:140]
    return result


# ── detectors (grounded extraction) ─────────────────────────────────────────
def detect_ownership(raw: dict) -> list:
    """Parent / owned-by relations — who controls this company."""
    out = []
    for r in (raw.get("wikidata", {}).get("relations") or []):
        if r["rel"] in ("parent", "owned_by"):
            out.append({"entity": r["name"],
                        "relation": "parent company" if r["rel"] == "parent" else "owned by",
                        "evidence": f"Wikidata {r['rel']} → {r['name']}", "source": "Wikidata"})
    return out


def detect_subsidiaries(raw: dict) -> list:
    """Subsidiaries / owned entities — each is a NEW scan target if it has a site."""
    out = []
    for r in (raw.get("wikidata", {}).get("relations") or []):
        if r["rel"] in ("subsidiary", "owner_of"):
            ev = f"Wikidata {r['rel']} → {r['name']}"
            if r.get("website"):
                ev += f"  ·  {r['website']}"
            out.append({"entity": r["name"], "relation": "subsidiary",
                        "website": r.get("website", ""), "evidence": ev,
                        "source": "Wikidata"})
    return out


def detect_ma_events(raw: dict) -> list:
    """M&A events from news + SEC 8-K filings."""
    out = []
    for n in raw.get("news", []):
        if not n.get("title"):
            continue
        out.append({"entity": n["title"][:90], "relation": "M&A news",
                    "evidence": f"{n.get('date','')}: {n['title'][:120]}",
                    "source": n.get("domain") or "GDELT"})
    for f in raw.get("filings", []):
        out.append({"entity": f.get("filer", "")[:90], "relation": "SEC 8-K",
                    "evidence": f"8-K filed {f.get('date','')} by {f.get('filer','')}",
                    "source": "SEC EDGAR"})
    return out


def scan_targets(raw: dict) -> list:
    """Related-entity domains — the NEW surfaces to scan (the recursive expander).
    De-duplicated registrable hosts from subsidiary/parent official sites."""
    seen, out = set(), []
    for r in (raw.get("wikidata", {}).get("relations") or []):
        site = r.get("website")
        if site:
            host = urlsplit(site).netloc or site
            if host and host not in seen:
                seen.add(host)
                out.append({"entity": r["name"], "relation": r["rel"], "url": site})
    return out
