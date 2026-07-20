#!/usr/bin/env python3
"""GPU swap-on-demand service (host, :8098).

Single 4090 can hold ONE of: the chat LLM (qwen3-30b, :8000) or the
Qwen3-Embedding-8B (4096-d, :8002) — not both. This tiny stdlib service lets
the containerized app request "put the card in embed mode" or "chat mode" on
demand; it wraps ``model.sh`` and SERIALIZES swaps behind a lock so two
requests can never both kill/relaunch the card (that froze the box once).

  POST /ensure  {"mode":"embed"|"chat"}  -> runs model.sh if needed, waits
                                            until ready, returns when resident
  GET  /status                            -> which model is currently up

model.sh already stop_gpu()s (kills residents, waits for free VRAM) then
serves + waits_ready, so a swap is atomic from our side; the lock just
prevents overlap. Idempotent: if the requested mode is already serving, it
returns immediately without touching the GPU.
"""
import json
import subprocess
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODEL_SH = "/mnt/projects/dev/framework-graph/model.sh"
PORT = 8098
# mode -> (readiness url, model.sh subcommand)
MODES = {
    "chat":  ("http://127.0.0.1:8000/v1/models", "coder"),
    "embed": ("http://127.0.0.1:8002/v1/models", "embed"),
}
_lock = threading.Lock()


def _up(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=2) as r:
            return r.status == 200
    except Exception:
        return False


def _resident() -> str:
    if _up(MODES["chat"][0]):
        return "chat"
    if _up(MODES["embed"][0]):
        return "embed"
    return "none"


MODEL_SH_LOG = "/tmp/gpu-swap-modelsh.log"


def _run_model_sh(sub: str) -> None:
    # stdout/stderr go to a FILE, never a pipe: model.sh's backgrounded serve
    # subshells inherit our fds, and a pipe held open by a descendant makes
    # communicate() hang forever even after timeout (bit us 2026-07-20).
    # start_new_session detaches the serve chain from our process group.
    with open(MODEL_SH_LOG, "ab") as log:
        subprocess.run(["bash", MODEL_SH, sub], stdout=log, stderr=log,
                       stdin=subprocess.DEVNULL, start_new_session=True, timeout=600)


def _ensure(mode: str) -> dict:
    if mode not in MODES:
        return {"ok": False, "error": f"unknown mode {mode!r}"}
    url, sub = MODES[mode]
    with _lock:
        if _up(url):
            return {"ok": True, "mode": mode, "ready": True, "swapped": False}
        # run the swap (blocks: stop_gpu + serve + wait_ready, ~40-90s).
        # One retry: a relaunch right after stop_gpu can fail marginally
        # (VRAM not fully drained -> KV cache short by ~50 MiB); the second
        # attempt starts from a settled card.
        attempts = 0
        ready = False
        while not ready and attempts < 2:
            attempts += 1
            _run_model_sh(sub)
            ready = _up(url)
        try:
            with open(MODEL_SH_LOG, "rb") as f:
                f.seek(max(f.seek(0, 2) - 400, 0))
                tail = f.read().decode(errors="replace")
        except OSError:
            tail = ""
        return {"ok": ready, "mode": mode, "ready": ready, "swapped": True,
                "attempts": attempts, "log": tail}


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.rstrip("/") == "/status":
            self._send(200, {"resident": _resident()})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        if self.path.rstrip("/") != "/ensure":
            return self._send(404, {"error": "not found"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
            mode = (body.get("mode") or "").strip()
        except Exception as e:
            return self._send(400, {"ok": False, "error": f"bad request: {e}"})
        res = _ensure(mode)
        self._send(200 if res.get("ok") else 503, res)

    def log_message(self, *a):  # quiet
        pass


if __name__ == "__main__":
    print(f"[gpu-swap] listening on :{PORT}; resident={_resident()}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
