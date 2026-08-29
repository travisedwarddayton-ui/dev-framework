"""web_scan — crawl a website and collect its technical surface as grounded
evidence: APIs, cloud providers, data services, databases.

This is HARNESS (Axiom I): pure functions called *from* the `web scan` phase
nodes in `framework_graph.py`. No state mutation happens here; nodes own the
state writes. Every finding carries the exact observed string it was derived
from (`evidence` + `source`) — nothing is invented (ground-or-research rule).

Design constraints honoured here:
  • Security/isolation — SSRF guard on every fetched URL (incl. redirects):
    private / loopback / link-local / cloud-metadata / reserved IPs are refused
    unless SCAN_ALLOW_PRIVATE=1. Non-http(s) schemes rejected.
  • Scalability — bounded crawl: same-origin only, max pages/depth, per-request
    timeout, capped response read, polite rate limit, robots.txt respected.
  • No bandaids — every network op is error-captured, never raised, so a dead
    site degrades to empty observations and the representational graph stays
    green with no `url` and no network.

Stdlib only (urllib / socket / ssl / ipaddress / html.parser) — no new deps.
"""
from __future__ import annotations

import html.parser
import ipaddress
import os
import re
import socket
import ssl
import time
import urllib.error
import urllib.request
import urllib.robotparser
from collections import deque
from urllib.parse import urljoin, urlparse, urlsplit


# ── config (read at call time; env-overridable) ───────────────────────────
def _cfg() -> dict:
    return {
        "max_pages": int(os.environ.get("SCAN_MAX_PAGES", "25")),
        "max_depth": int(os.environ.get("SCAN_MAX_DEPTH", "2")),
        "timeout": float(os.environ.get("SCAN_TIMEOUT", "10")),
        "respect_robots": os.environ.get("SCAN_RESPECT_ROBOTS", "1") != "0",
        "allow_private": os.environ.get("SCAN_ALLOW_PRIVATE", "0") == "1",
        "user_agent": os.environ.get(
            "SCAN_USER_AGENT",
            "dev-framework-webscan/1.0 (+requirements-analysis; respectful)"),
        "rate_delay": float(os.environ.get("SCAN_RATE_DELAY", "0.3")),
        "max_bytes": int(os.environ.get("SCAN_MAX_BYTES", str(2_000_000))),
        # DOM rendering (HARD RULE: APIs are discovered from the rendered DOM)
        "nav_timeout_ms": int(os.environ.get("SCAN_NAV_TIMEOUT_MS", "20000")),
        "settle_ms": int(os.environ.get("SCAN_SETTLE_MS", "2500")),
        "scan_js": os.environ.get("SCAN_JS", "1") != "0",
        # Some egress paths MITM TLS with a CA the browser doesn't trust; gate it.
        "ignore_https_errors": os.environ.get("SCAN_IGNORE_HTTPS_ERRORS", "0") == "1",
    }


# Paths probed once at the site root to discover API/contract surface.
API_PROBE_PATHS = ["/openapi.json", "/swagger.json", "/swagger/v1/swagger.json",
                   "/api-docs", "/v1", "/api", "/graphql", "/.well-known/openid-configuration"]
WELL_KNOWN_PATHS = ["/.well-known/security.txt", "/robots.txt", "/sitemap.xml"]


# ── SSRF guard ─────────────────────────────────────────────────────────────
def _ip_is_public(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return not (addr.is_private or addr.is_loopback or addr.is_link_local
                or addr.is_multicast or addr.is_reserved or addr.is_unspecified)


def _resolve_ips(host: str) -> list:
    try:
        infos = socket.getaddrinfo(host, None)
        return sorted({i[4][0] for i in infos})
    except OSError:
        return []


def validate_url(raw: str, allow_private: bool = False) -> tuple:
    """Return (normalized_url, error). error is None when safe to fetch.
    Rejects non-http(s) schemes and hosts that resolve to non-public IPs."""
    if not raw or not isinstance(raw, str):
        return None, "empty url"
    raw = raw.strip()
    if "://" not in raw:
        raw = "https://" + raw
    p = urlparse(raw)
    if p.scheme not in ("http", "https"):
        return None, f"scheme not allowed: {p.scheme}"
    if not p.hostname:
        return None, "no host"
    if allow_private:
        return raw, None
    ips = _resolve_ips(p.hostname)
    if not ips:
        return None, f"dns resolution failed: {p.hostname}"
    bad = [ip for ip in ips if not _ip_is_public(ip)]
    if bad:
        return None, f"refusing non-public host {p.hostname} → {bad}"
    return raw, None


# ── safe fetching (validates redirect targets too) ─────────────────────────
class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    allow_private = False

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _, err = validate_url(newurl, self.allow_private)
        if err:
            raise urllib.error.URLError(f"unsafe redirect blocked: {err}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _opener(allow_private: bool):
    h = _SafeRedirectHandler()
    h.allow_private = allow_private
    return urllib.request.build_opener(h)


def _fetch(url: str, cfg: dict, method: str = "GET") -> dict:
    """Fetch one URL safely. Returns a record dict; never raises."""
    norm, err = validate_url(url, cfg["allow_private"])
    if err:
        return {"url": url, "error": err}
    req = urllib.request.Request(norm, method=method,
                                 headers={"User-Agent": cfg["user_agent"],
                                          "Accept": "*/*"})
    try:
        with _opener(cfg["allow_private"]).open(req, timeout=cfg["timeout"]) as r:
            body = r.read(cfg["max_bytes"])
            ctype = r.headers.get("Content-Type", "")
            text = body.decode("utf-8", "replace") if "text" in ctype or \
                "json" in ctype or "javascript" in ctype or "xml" in ctype else ""
            return {"url": r.geturl(), "status": r.status,
                    "headers": {k: v for k, v in r.headers.items()},
                    "content_type": ctype, "body": text}
    except urllib.error.HTTPError as e:
        return {"url": norm, "status": e.code,
                "headers": {k: v for k, v in (e.headers or {}).items()},
                "error": f"http {e.code}"}
    except Exception as e:
        return {"url": norm, "error": str(e)[:160]}


# ── HTML asset / link extraction ───────────────────────────────────────────
class _Assets(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.links, self.assets = [], []

    def handle_starttag(self, tag, attrs):
        d = dict(attrs)
        if tag == "a" and d.get("href"):
            self.links.append(d["href"])
        if tag == "script" and d.get("src"):
            self.assets.append(d["src"])
        if tag == "link" and d.get("href"):
            self.assets.append(d["href"])
        if tag in ("img", "iframe") and d.get("src"):
            self.assets.append(d["src"])


# inline endpoint / connection-string signals (used when scanning JS bundles &
# rendered DOM as a SUPPLEMENT to runtime capture — broadened to catch common
# WordPress/admin endpoints and generic absolute API URLs, not just /api paths)
_ENDPOINT_RE = re.compile(
    r"""['"`](/(?:api|graphql|gql|rest|rpc|v\d|wp-json|wp-admin/admin-ajax\.php|"""
    r"""ajax|_next/data|graphiql)[A-Za-z0-9_\-/.]*)['"`]""")
_ABS_API_RE = re.compile(
    r"""https?://[A-Za-z0-9.\-]+/(?:api|graphql|gql|rest|rpc|v\d|wp-json|"""
    r"""admin-ajax\.php)[A-Za-z0-9_\-/.]*""")
_CONN_STR_RE = re.compile(
    r"\b(postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|amqp|mssql|clickhouse)://[^\s'\"`<>]+",
    re.I)
# parses RFC-8288 Link header parts: <url>; rel="..."
_LINK_RE = re.compile(r"""<([^>]+)>\s*;\s*rel="?([^";,]+)"?""")


def _extract_html(rec: dict, origin: str) -> tuple:
    parser = _Assets()
    try:
        parser.feed(rec.get("body", "") or "")
    except Exception:
        pass
    same, asset_hosts = [], []
    for href in parser.links:
        u = urljoin(rec["url"], href)
        if urlsplit(u).netloc == origin:
            same.append(u.split("#")[0])
    for a in parser.assets:
        u = urljoin(rec["url"], a)
        host = urlsplit(u).netloc
        if host:
            asset_hosts.append(host)
    return same, asset_hosts


# ── DOM rendering (HARD RULE: APIs are discovered from the rendered DOM) ─────
_API_RESOURCE_TYPES = {"xhr", "fetch", "eventsource", "websocket"}


def _is_api_request(resource_type: str, content_type: str, url: str) -> bool:
    """A request counts as an API call if the browser classified it as
    xhr/fetch/websocket/eventsource, OR the response is JSON, OR it's GraphQL."""
    if resource_type in _API_RESOURCE_TYPES:
        return True
    if "json" in (content_type or "").lower():
        return True
    if "graphql" in url.lower():
        return True
    return False


def _dom_crawl(start: str, root: str, origin: str, rp, cfg: dict, obs: dict):
    """Render pages in headless Chromium, EXECUTE their JS, and capture every
    network request the page actually makes. This is how APIs are discovered —
    runtime XHR/fetch/websocket calls, including third-party and dynamically
    constructed endpoints that never appear in the static HTML."""
    from playwright.sync_api import sync_playwright

    def allowed(u: str) -> bool:
        if rp is None:
            return True
        try:
            return rp.can_fetch(cfg["user_agent"], u)
        except Exception:
            return True

    script_urls, seen, q = set(), set(), deque([(start, 0)])
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
        ctx = browser.new_context(
            user_agent=cfg["user_agent"],
            ignore_https_errors=cfg["ignore_https_errors"])
        obs["dom_rendered"] = True
        while q and len(obs["pages"]) < cfg["max_pages"]:
            url, depth = q.popleft()
            if url in seen or depth > cfg["max_depth"] or not allowed(url):
                continue
            seen.add(url)
            page = ctx.new_page()
            captured = []

            def on_response(resp):
                try:
                    req = resp.request
                    ct = resp.headers.get("content-type", "")
                    rt = req.resource_type
                    if _is_api_request(rt, ct, resp.url):
                        captured.append({"url": resp.url, "method": req.method,
                                         "status": resp.status, "content_type": ct,
                                         "resource_type": rt, "page": url})
                    if rt == "script" and urlsplit(resp.url).netloc == origin:
                        script_urls.add(resp.url)
                except Exception:
                    pass

            page.on("response", on_response)
            main_headers, main_status = {}, None
            try:
                r = page.goto(url, wait_until="domcontentloaded",
                              timeout=cfg["nav_timeout_ms"])
                if r:
                    main_status = r.status
                    main_headers = r.headers
                try:                       # let XHR/fetch fire, then settle
                    page.wait_for_load_state("networkidle",
                                             timeout=cfg["settle_ms"])
                except Exception:
                    page.wait_for_timeout(cfg["settle_ms"])
                content = page.content()
                links = page.eval_on_selector_all(
                    "a[href]", "els => els.map(e => e.href)")
            except Exception as e:
                obs["errors"].append(f"{url}: {str(e).splitlines()[0][:120]}")
                page.close()
                continue
            finally:
                page.wait_for_timeout(50)
            page.close()

            obs["network_apis"].extend(captured)
            for c in captured:                     # request hosts feed all detectors
                obs["asset_hosts"].append(urlsplit(c["url"]).netloc)
            obs["endpoints"].extend(_ENDPOINT_RE.findall(content))
            obs["endpoints"].extend(_ABS_API_RE.findall(content))
            obs["conn_strings"].extend(
                f"{m.group(0)[:80]}  (in {url})" for m in _CONN_STR_RE.finditer(content))
            obs["pages"].append({"url": url, "status": main_status,
                                 "headers": main_headers,
                                 "body_excerpt": content[:1500]})
            for href in links:
                if urlsplit(href).netloc == origin and href.split("#")[0] not in seen:
                    q.append((href.split("#")[0], depth + 1))
        browser.close()

    # SUPPLEMENT: fetch same-origin JS bundles and regex them for endpoints that
    # exist in code but weren't called during this render (urllib's TLS works
    # where the browser's may be MITM'd).
    if cfg["scan_js"]:
        for su in sorted(script_urls)[:30]:
            jr = _fetch(su, cfg)
            jb = jr.get("body", "") or ""
            if jb:
                obs["endpoints"].extend(_ENDPOINT_RE.findall(jb))
                obs["endpoints"].extend(_ABS_API_RE.findall(jb))
                obs["conn_strings"].extend(
                    f"{m.group(0)[:80]}  (in {su})" for m in _CONN_STR_RE.finditer(jb))
            time.sleep(cfg["rate_delay"])


# ── crawl ───────────────────────────────────────────────────────────────────
def crawl(start_url: str) -> dict:
    """Bounded, same-origin, SSRF-guarded crawl that RENDERS the DOM (executes
    JS) to discover APIs from runtime network calls. Returns an observations
    dict; returns an empty (but well-formed) structure on a fatal precondition so
    callers never special-case failure. If DOM rendering itself fails (e.g.
    Playwright/Chromium unavailable), that is recorded LOUDLY in errors and
    `dom_rendered=False` — it is NOT silently downgraded to static-only, because
    DOM-level API discovery is a hard requirement."""
    cfg = _cfg()
    obs = {"start_url": start_url, "origin": None, "pages": [], "asset_hosts": [],
           "endpoints": [], "conn_strings": [], "network_apis": [], "dns": {},
           "tls": {}, "robots": None, "sitemap_urls": [], "api_probes": {},
           "dom_rendered": False, "errors": []}

    norm, err = validate_url(start_url, cfg["allow_private"])
    if err:
        obs["errors"].append(f"start url rejected: {err}")
        return obs
    sp = urlsplit(norm)
    origin = sp.netloc
    root = f"{sp.scheme}://{origin}"
    obs["origin"] = origin

    # site-level: DNS, TLS, robots, sitemap (urllib — complements the browser)
    host = sp.hostname
    try:
        _, aliases, ips = socket.gethostbyname_ex(host)
        obs["dns"] = {"host": host, "ips": ips, "aliases": aliases}
    except OSError as e:
        obs["dns"] = {"host": host, "error": str(e)[:120]}
    if sp.scheme == "https":
        try:
            sslctx = ssl.create_default_context()
            with socket.create_connection((host, sp.port or 443),
                                          timeout=cfg["timeout"]) as sock:
                with sslctx.wrap_socket(sock, server_hostname=host) as ss:
                    cert = ss.getpeercert()
            obs["tls"] = {"issuer": dict(x[0] for x in cert.get("issuer", [])),
                          "subject": dict(x[0] for x in cert.get("subject", []))}
        except Exception as e:
            obs["tls"] = {"error": str(e)[:120]}

    rp = None
    robots = _fetch(urljoin(root, "/robots.txt"), cfg)
    if robots.get("body"):
        obs["robots"] = robots["body"][:4000]
        if cfg["respect_robots"]:
            rp = urllib.robotparser.RobotFileParser()
            rp.parse(robots["body"].splitlines())
    sm = _fetch(urljoin(root, "/sitemap.xml"), cfg)
    if sm.get("body"):
        obs["sitemap_urls"] = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>",
                                         sm["body"])[:50]

    # DOM render + runtime API capture (the core of API discovery)
    try:
        _dom_crawl(norm, root, origin, rp, cfg, obs)
    except Exception as e:
        obs["errors"].append(
            f"DOM render unavailable ({str(e).splitlines()[0][:120]}); "
            "API discovery REQUIRES a working headless browser — install "
            "playwright + chromium.")

    # one-shot API/contract probes at root. Record whether the response actually
    # looks like JSON — SPA hosts return 200 text/html (the app shell) for ANY
    # path, so status alone is not evidence of an API (see detect_apis).
    for path in API_PROBE_PATHS:
        pr = _fetch(urljoin(root, path), cfg)
        if "status" in pr:
            body = (pr.get("body", "") or "")
            ct = pr.get("content_type", "")
            stripped = body.lstrip()
            looks_json = "json" in ct.lower() or stripped[:1] in ("{", "[")
            obs["api_probes"][path] = {
                "status": pr["status"], "content_type": ct,
                "looks_json": looks_json, "excerpt": body[:300]}
        time.sleep(cfg["rate_delay"])

    obs["asset_hosts"] = sorted(set(obs["asset_hosts"]))
    obs["endpoints"] = sorted(set(obs["endpoints"]))[:120]
    return obs


# ── signature tables (grounded, general — no per-company hardcoding) ────────
# Each entry: (substring/regex, canonical product name). Matched against the
# stated evidence field; the matched string is recorded as `evidence`.
CLOUD_HEADER_SIGS = [
    ("x-amz-", "AWS"), ("amazons3", "AWS S3"), ("x-amzn-", "AWS"),
    ("awselb", "AWS ELB"), ("x-azure", "Microsoft Azure"),
    ("x-ms-", "Microsoft Azure"), ("x-goog-", "Google Cloud"),
    ("gws", "Google Cloud (GFE)"), ("x-google", "Google Cloud"),
    ("cf-ray", "Cloudflare"), ("cloudflare", "Cloudflare"),
    ("x-served-by", "Fastly"), ("x-vercel", "Vercel"),
    ("x-nf-request-id", "Netlify"), ("server: netlify", "Netlify"),
    ("x-fly-request-id", "Fly.io"), ("x-render", "Render"),
    ("oracle-cloud", "Oracle Cloud"), ("x-akamai", "Akamai"),
]
CLOUD_HOST_SIGS = [
    ("amazonaws.com", "AWS"), ("cloudfront.net", "AWS CloudFront"),
    ("azureedge.net", "Microsoft Azure CDN"), ("windows.net", "Microsoft Azure"),
    ("azurewebsites.net", "Microsoft Azure"), ("googleusercontent.com", "Google Cloud"),
    ("appspot.com", "Google App Engine"), ("googleapis.com", "Google Cloud"),
    ("cloudflare.net", "Cloudflare"), ("vercel.app", "Vercel"),
    ("netlify.app", "Netlify"), ("fastly.net", "Fastly"),
    ("akamaized.net", "Akamai"), ("herokuapp.com", "Heroku"),
]
DATA_SERVICE_SIGS = [
    ("firebaseio.com", "Google Firebase"), ("firebase", "Google Firebase"),
    ("supabase.co", "Supabase"), ("supabase", "Supabase"),
    ("algolia", "Algolia"), ("segment.com", "Segment"), ("segment.io", "Segment"),
    ("google-analytics", "Google Analytics"), ("googletagmanager", "Google Tag Manager"),
    ("mixpanel", "Mixpanel"), ("amplitude", "Amplitude"),
    ("snowflakecomputing.com", "Snowflake"), ("contentful", "Contentful"),
    ("sanity.io", "Sanity"), ("stripe", "Stripe"), ("hubspot", "HubSpot"),
    ("intercom", "Intercom"), ("sentry", "Sentry"), ("cloudinary", "Cloudinary"),
    ("twilio", "Twilio"), ("sendgrid", "SendGrid"), ("braze", "Braze"),
    ("posthog", "PostHog"), ("datadog", "Datadog"),
]
DATABASE_SIGS = [
    ("firestore", "Google Firestore"), ("firebaseio.com", "Firebase Realtime DB"),
    ("supabase.co", "Supabase (PostgreSQL)"), ("mongodb.net", "MongoDB Atlas"),
    ("rds.amazonaws.com", "AWS RDS"), ("redis", "Redis"),
    ("elasticsearch", "Elasticsearch"), ("elastic.co", "Elastic Cloud"),
    ("dynamodb", "AWS DynamoDB"), ("cosmos.azure.com", "Azure Cosmos DB"),
    ("planetscale", "PlanetScale (MySQL)"), ("neon.tech", "Neon (PostgreSQL)"),
    ("cockroachlabs", "CockroachDB"), ("clickhouse", "ClickHouse"),
]
CONN_SCHEME_DB = {
    "postgres": "PostgreSQL", "postgresql": "PostgreSQL", "mysql": "MySQL",
    "mongodb": "MongoDB", "mongodb+srv": "MongoDB", "redis": "Redis",
    "amqp": "RabbitMQ/AMQP", "mssql": "Microsoft SQL Server",
    "clickhouse": "ClickHouse",
}

# additional managed-DB / DBaaS / search / vector host substrings. These flow
# through asset_hosts (runtime request hosts are pushed there) and DNS aliases.
DATABASE_SIGS += [
    ("documents.azure.com", "Azure Cosmos DB"),
    ("cache.amazonaws.com", "AWS ElastiCache (Redis)"),
    ("redislabs.com", "Redis Cloud"), ("redis-cloud.com", "Redis Cloud"),
    ("upstash.io", "Upstash (Redis/Vector)"),
    ("mongodb.com", "MongoDB Atlas"), ("data.mongodb-api.com", "MongoDB Atlas Data API"),
    ("cockroachlabs.cloud", "CockroachDB Cloud"),
    ("redshift.amazonaws.com", "AWS Redshift"),
    ("bigquery.googleapis.com", "Google BigQuery"),
    ("timescale.com", "TimescaleDB"), ("aivencloud.com", "Aiven"),
    ("xata.sh", "Xata (PostgreSQL)"), ("turso.io", "Turso (libSQL)"),
    ("fauna.com", "Fauna"), ("singlestore.com", "SingleStore"),
    ("couchbase.com", "Couchbase Capella"),
    ("pinecone.io", "Pinecone (vector)"), ("weaviate.network", "Weaviate (vector)"),
    ("weaviate.cloud", "Weaviate (vector)"), ("qdrant.io", "Qdrant (vector)"),
    ("typesense.net", "Typesense"), ("algolia", "Algolia"),
    ("meilisearch", "Meilisearch"), ("prisma-data.net", "Prisma Data Proxy"),
    ("firebasedatabase.app", "Firebase Realtime DB"),
]

# DATABASE-AS-API URL signatures: managed DB / search / vector services that
# answer queries DIRECTLY from the browser over HTTP. Matched against the
# runtime-captured network requests (and inline endpoints) — these are the only
# genuine "database calls" observable client-side; everything else is behind the
# backend API and is correctly reported as a grounded zero.
DB_API_URL_SIGS = [
    ("/rest/v1/", "Supabase / PostgREST (PostgreSQL)"),
    (".supabase.co", "Supabase (PostgreSQL)"), (".supabase.in", "Supabase (PostgreSQL)"),
    ("firestore.googleapis.com", "Google Firestore"),
    (":runquery", "Google Firestore"), (":batchget", "Google Firestore"),
    ("firebaseio.com", "Firebase Realtime DB"),
    ("firebasedatabase.app", "Firebase Realtime DB"),
    ("data.mongodb-api.com", "MongoDB Atlas Data API"),
    ("/action/find", "MongoDB Atlas Data API"), ("/action/aggregate", "MongoDB Atlas Data API"),
    ("/v1/graphql", "Hasura GraphQL (PostgreSQL)"),
    ("/_search", "Elasticsearch / OpenSearch"), ("/_msearch", "Elasticsearch / OpenSearch"),
    (".es.amazonaws.com", "AWS OpenSearch/Elasticsearch"),
    (".algolia.net", "Algolia"), (".algolianet.com", "Algolia"),
    (".typesense.net", "Typesense"), ("/indexes/", "Meilisearch / Typesense search"),
    ("/_all_docs", "CouchDB"), ("/_changes", "CouchDB"),
    (".upstash.io", "Upstash (Redis/Vector)"),
    (".turso.io", "Turso (libSQL)"), (".xata.sh", "Xata (PostgreSQL)"),
    ("db.fauna.com", "Fauna"),
    (".pinecone.io", "Pinecone (vector)"), (".weaviate.network", "Weaviate (vector)"),
    (".weaviate.cloud", "Weaviate (vector)"), (".qdrant.io", "Qdrant (vector)"),
]


def _dedup(findings: list) -> list:
    out, seen = [], set()
    for f in findings:
        k = (f["name"], f["source"], f["evidence"][:80])
        if k not in seen:
            seen.add(k)
            out.append(f)
    return out


def _match_hosts(hosts: list, sigs: list, source: str) -> list:
    out = []
    for h in hosts:
        for needle, name in sigs:
            if needle in h.lower():
                out.append({"name": name, "evidence": h, "source": source})
    return out


def _match_headers(pages: list, sigs: list) -> list:
    out = []
    for pg in pages:
        for k, v in (pg.get("headers") or {}).items():
            blob = f"{k}: {v}".lower()
            for needle, name in sigs:
                if needle in blob:
                    out.append({"name": name, "evidence": f"{k}: {v}",
                                "source": f"header @ {pg.get('url')}"})
    return out


# ── detectors (grounded extraction over observations) ───────────────────────
def detect_cloud_providers(obs: dict) -> list:
    f = _match_headers(obs.get("pages", []), CLOUD_HEADER_SIGS)
    f += _match_hosts(obs.get("asset_hosts", []), CLOUD_HOST_SIGS, "asset host")
    f += _match_hosts(obs.get("dns", {}).get("aliases", []), CLOUD_HOST_SIGS, "dns cname")
    f += _match_hosts(obs.get("dns", {}).get("aliases", []), [(n, c) for n, c in
                      [("amazonaws", "AWS"), ("azure", "Microsoft Azure"),
                       ("google", "Google Cloud"), ("cloudflare", "Cloudflare")]],
                      "dns cname")
    issuer = (obs.get("tls", {}).get("issuer") or {}).get("organizationName", "")
    for needle, name in [("amazon", "AWS (ACM cert)"), ("google", "Google (cert)"),
                         ("microsoft", "Microsoft (cert)"), ("cloudflare", "Cloudflare (cert)")]:
        if needle in issuer.lower():
            f.append({"name": name, "evidence": f"TLS issuer: {issuer}", "source": "tls"})
    return _dedup(f)


def detect_data_services(obs: dict) -> list:
    f = _match_hosts(obs.get("asset_hosts", []), DATA_SERVICE_SIGS, "asset host")
    for ep in obs.get("endpoints", []):
        for needle, name in DATA_SERVICE_SIGS:
            if needle in ep.lower():
                f.append({"name": name, "evidence": ep, "source": "inline endpoint"})
    return _dedup(f)


def detect_databases(obs: dict) -> list:
    f = _match_hosts(obs.get("asset_hosts", []), DATABASE_SIGS, "asset host")
    f += _match_hosts(obs.get("dns", {}).get("aliases", []), DATABASE_SIGS, "dns cname")
    for cs in obs.get("conn_strings", []):
        scheme = cs.split("://", 1)[0].lower()
        name = CONN_SCHEME_DB.get(scheme, f"{scheme} (connection string)")
        f.append({"name": name, "evidence": cs, "source": "connection string leak"})
    # database-as-API: managed DB / search / vector services queried DIRECTLY
    # from the rendered DOM at runtime. This is where real client-side
    # "database calls" surface — scan the captured network requests' URLs.
    for c in obs.get("network_apis", []) or []:
        u = (c.get("url") or "").lower()
        for needle, name in DB_API_URL_SIGS:
            if needle in u:
                f.append({"name": name,
                          "evidence": f"{c.get('method', 'GET')} {c.get('url')}".strip(),
                          "source": "DOM runtime DB-API call"})
    for ep in obs.get("endpoints", []):
        low = ep.lower()
        for needle, name in DATABASE_SIGS:
            if needle in low:
                f.append({"name": name, "evidence": ep, "source": "inline endpoint"})
        for needle, name in DB_API_URL_SIGS:
            if needle in low:
                f.append({"name": name, "evidence": ep, "source": "inline endpoint"})
    return _dedup(f)


def detect_apis(obs: dict) -> list:
    f = []
    # PRIMARY: APIs actually called from the rendered DOM at runtime (HARD RULE).
    # Group by (method, host + path) so query-string variants of one endpoint
    # collapse to a single grounded finding.
    net = {}
    for c in obs.get("network_apis", []) or []:
        sp = urlsplit(c["url"])
        ckey = (c.get("method", "GET"), sp.netloc + sp.path)
        rec = net.setdefault(ckey, {"statuses": set(), "ct": c.get("content_type", ""),
                                    "rt": c.get("resource_type", ""), "pages": set()})
        rec["statuses"].add(c.get("status"))
        rec["pages"].add(c.get("page"))
    for (method, hostpath), rec in net.items():
        u = hostpath.lower()
        name = "GraphQL endpoint" if "graphql" in u or "gql" in u \
            else "WebSocket API" if rec["rt"] == "websocket" \
            else "WordPress admin-ajax" if "admin-ajax.php" in u \
            else "WordPress REST API" if "wp-json" in u \
            else "REST/XHR endpoint (runtime)"
        f.append({"name": name,
                  "evidence": f"{method} {hostpath} → {sorted(s for s in rec['statuses'] if s)} "
                              f"[{rec['rt']}/{rec['ct'].split(';')[0]}]".strip(),
                  "source": f"DOM runtime capture ({len(rec['pages'])} page(s))"})
    # SUPPLEMENT: contract probes at root.
    for path, pr in (obs.get("api_probes") or {}).items():
        st, ct = pr.get("status"), pr.get("content_type", "")
        body = (pr.get("excerpt") or "").lower()
        looks_json = pr.get("looks_json")
        ev = f"{path} → HTTP {st} {ct}".strip()
        # A bare 200 text/html is the SPA catch-all shell, NOT an API. Require
        # the response to actually look like the contract it claims to be.
        if "openapi" in path or "swagger" in path:
            if st and st < 400 and looks_json and ("openapi" in body or "swagger" in body):
                f.append({"name": "OpenAPI/Swagger", "evidence": ev, "source": "root probe"})
        elif "graphql" in path:
            # GraphQL endpoints answer GET with 400/405 or a JSON error mentioning graphql
            if st in (200, 400, 405) and ("graphql" in body or looks_json):
                f.append({"name": "GraphQL endpoint", "evidence": ev, "source": "root probe"})
        elif "openid" in path:
            if st and st < 400 and looks_json and "issuer" in body:
                f.append({"name": "OIDC discovery", "evidence": ev, "source": "root probe"})
        else:  # /api, /v1 — only a JSON response is real evidence of an API
            if st and st < 400 and looks_json:
                f.append({"name": "REST endpoint", "evidence": ev, "source": "root probe"})
    for ep in obs.get("endpoints", []):
        if "api.w.org" in ep:               # WordPress rel namespace, not an endpoint
            continue
        if ep.rsplit("?", 1)[0].endswith((".js", ".css", ".map")):  # asset, not an API
            continue
        f.append({"name": "REST/RPC endpoint" if "graphql" not in ep else "GraphQL endpoint",
                  "evidence": ep, "source": "inline reference"})
    # Allow / Link headers advertising an API surface. A Link header repeats on
    # every page but also carries page-specific parts (e.g. WordPress appends a
    # per-post shortlink), so collapse on the API TARGET, not the raw header:
    # parse <url>; rel="…", keep only API-namespace rels, and dedup by url. One
    # "WordPress REST API @ /wp-json/" finding, with a page count as provenance.
    hdr_seen = {}
    for pg in obs.get("pages", []):
        for k, v in (pg.get("headers") or {}).items():
            kl = k.lower()
            if kl == "link" and v:
                for url, rel in _LINK_RE.findall(v):
                    if "api" in rel.lower() or "wp-json" in url or "/api" in url:
                        # normalise all wp-json/* resource links to the API root
                        # so one WordPress REST API is one finding, not per-post
                        if "wp-json" in url:
                            url = url[:url.index("wp-json") + len("wp-json")] + "/"
                        hdr_seen.setdefault(url, []).append(pg.get("url"))
            elif kl == "allow" and v:
                hdr_seen.setdefault(f"Allow: {v}", []).append(pg.get("url"))
    for ev, urls in hdr_seen.items():
        name = "WordPress REST API" if "wp-json" in ev else "API surface (header)"
        evidence = ev if ev.startswith("Allow:") else f"API root advertised: {ev}"
        f.append({"name": name, "evidence": evidence[:200],
                  "source": f"Link/Allow header on {len(urls)} page(s)"})
    return _dedup(f)
