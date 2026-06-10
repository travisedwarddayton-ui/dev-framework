"""Web chat over the discovery call's extracted REQUIREMENTS / value chain.

Launched by the graph's final `chat` stage. Reads grounding knowledge from
chat_context.json (written by the graph) and answers via the generator LLM on
CHAT_BASE_URL. Self-contained — stdlib http.server + the OpenAI client.
"""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from openai import OpenAI

HERE = os.path.dirname(os.path.abspath(__file__))
CTX = os.path.join(HERE, "video_test", "chat_context.json")
PORT = int(os.environ.get("CHAT_PORT", "8095"))
LLM = OpenAI(base_url=os.environ.get("CHAT_BASE_URL", "http://127.0.0.1:8001/v1"),
             api_key=os.environ.get("CHAT_API_KEY", "sk-local-chat"), timeout=120.0)
MODEL = os.environ.get("CHAT_MODEL", "qwen2.5-vl-7b")

SYS = ("You are an analyst answering questions about a software discovery call's "
       "REQUIREMENTS and reconstructed value chain. Ground every answer ONLY in "
       "the KNOWLEDGE below. If something isn't covered, say so plainly.\n\n"
       "KNOWLEDGE:\n{kb}")

HTML = """<!doctype html><html><head><meta charset=utf-8>
<title>Talk to the requirements</title>
<style>
 body{font-family:-apple-system,Segoe UI,Helvetica,sans-serif;margin:0;background:#f4f6f8;color:#1f2430}
 header{background:#3d6b73;color:#fff;padding:14px 20px;font-weight:600}
 #log{max-width:820px;margin:18px auto;padding:0 16px}
 .msg{padding:12px 14px;border-radius:10px;margin:10px 0;line-height:1.45;white-space:pre-wrap}
 .u{background:#dcf0dc;align-self:flex-end}
 .a{background:#fff;border:1px solid #e3e6ea}
 .role{font-size:11px;text-transform:uppercase;letter-spacing:.05em;color:#6b7280;margin-bottom:4px}
 #bar{position:sticky;bottom:0;background:#f4f6f8;padding:12px 16px;max-width:820px;margin:0 auto;display:flex;gap:8px}
 #q{flex:1;padding:12px;border:1px solid #c7ccd2;border-radius:10px;font-size:15px}
 button{background:#3d6b73;color:#fff;border:0;border-radius:10px;padding:0 18px;font-size:15px;cursor:pointer}
 .hint{max-width:820px;margin:6px auto 0;padding:0 16px;color:#6b7280;font-size:13px}
</style></head><body>
<header>Talk to the requirements</header>
<div class=hint>Ask about the data/information requirements, the value stream, systems, or what to automate.</div>
<div id=log></div>
<div id=bar><input id=q placeholder="e.g. What's the highest-value thing to automate?" autofocus>
<button onclick=ask()>Ask</button></div>
<script>
const log=document.getElementById('log'),q=document.getElementById('q');
function add(role,text){const d=document.createElement('div');d.className='msg '+(role=='you'?'u':'a');
 d.innerHTML='<div class=role>'+role+'</div>'+text.replace(/</g,'&lt;');log.appendChild(d);window.scrollTo(0,9e9);}
async function ask(){const text=q.value.trim();if(!text)return;add('you',text);q.value='';
 const t=document.createElement('div');t.className='msg a';t.innerHTML='<div class=role>analyst</div>…';log.appendChild(t);
 try{const r=await fetch('/ask',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({q:text})});
  const j=await r.json();t.innerHTML='<div class=role>analyst</div>'+j.answer.replace(/</g,'&lt;');}
 catch(e){t.innerHTML='<div class=role>analyst</div>(error)';}window.scrollTo(0,9e9);}
q.addEventListener('keydown',e=>{if(e.key=='Enter')ask();});
</script></body></html>"""


def _kb():
    try:
        return json.dumps(json.load(open(CTX)))[:8000]
    except Exception:
        return "{}"


class H(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="application/json"):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("content-type", ctype)
        self.send_header("content-length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self._send(200, HTML, "text/html")
        elif self.path == "/health":
            self._send(200, '{"ok":true}')
        else:
            self._send(404, "{}")

    def do_POST(self):
        if self.path != "/ask":
            return self._send(404, "{}")
        n = int(self.headers.get("content-length", 0) or 0)
        q = json.loads(self.rfile.read(n) or b"{}").get("q", "")
        try:
            r = LLM.chat.completions.create(
                model=MODEL, temperature=0.2, max_tokens=400,
                messages=[{"role": "system", "content": SYS.format(kb=_kb())},
                          {"role": "user", "content": q}])
            ans = r.choices[0].message.content
        except Exception as e:
            ans = f"(LLM error: {e})"
        self._send(200, json.dumps({"answer": ans}))

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    print(f"chat UI on :{PORT}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
