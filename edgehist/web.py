from __future__ import annotations

import json
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import db
from .search import recent_records, search_records
from .timeconv import iso_utc_to_local_display


def _record_dict(record):
    return {"id": record.id, "kind": record.kind, "time": iso_utc_to_local_display(record.time_utc), "title": record.title, "domain": record.domain, "target": record.target, "extra": record.extra}


def page_html() -> str:
    return """<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>EdgeHist / History Atlas</title>
<style>
:root{--ink:#e9f0ee;--muted:#8eaaa4;--bg:#071110;--panel:#10201e;--line:#25433e;--accent:#d5f36b;--warm:#ff9c64}*{box-sizing:border-box}body{margin:0;background:radial-gradient(circle at 82% 8%,#173d36 0,transparent 34%),var(--bg);color:var(--ink);font:15px/1.5 Inter,Segoe UI,sans-serif;min-height:100vh}.shell{max-width:1180px;margin:auto;padding:38px 24px 70px}.mast{display:flex;justify-content:space-between;align-items:end;border-bottom:1px solid var(--line);padding-bottom:24px;margin-bottom:25px}.eyebrow{letter-spacing:.18em;color:var(--accent);font-size:11px;text-transform:uppercase}.brand{font:500 clamp(32px,6vw,72px)/.95 Georgia,serif;margin:9px 0 0}.intro{color:var(--muted);max-width:360px;text-align:right}.search{display:flex;gap:10px;margin:28px 0}.search input{flex:1;background:#0a1716;border:1px solid var(--line);color:var(--ink);padding:15px 17px;border-radius:8px;font-size:16px;outline:none}.search input:focus{border-color:var(--accent)}button{border:0;border-radius:8px;background:var(--accent);color:#142114;padding:0 24px;font-weight:700;cursor:pointer}.filters{display:flex;gap:9px;flex-wrap:wrap;margin-bottom:23px}.filters button{background:transparent;color:var(--muted);border:1px solid var(--line);padding:8px 13px}.filters button.active,.filters button:hover{border-color:var(--accent);color:var(--accent)}.meta{color:var(--muted);font-size:13px;margin:12px 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:12px}.item{background:linear-gradient(140deg,#122421,#0c1918);border:1px solid var(--line);border-radius:12px;padding:17px;min-height:142px;transition:.18s transform,.18s border-color}.item:hover{transform:translateY(-3px);border-color:#6c9c84}.tag{color:var(--warm);font-size:11px;letter-spacing:.12em;text-transform:uppercase}.item h3{font-size:16px;font-weight:600;margin:9px 0;color:#f3f7e9}.url{color:#9dc7b6;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.time{color:var(--muted);font-size:12px;margin-top:13px}.open{display:inline-block;color:var(--accent);font-size:12px;margin-top:12px;text-decoration:none}.empty{padding:55px 10px;text-align:center;color:var(--muted)}@media(max-width:650px){.mast{display:block}.intro{text-align:left;margin-top:13px}.search{height:46px}.search button{padding:0 16px}}
</style></head><body><main class='shell'><header class='mast'><div><div class='eyebrow'>Local archive / Microsoft Edge</div><div class='brand'>History Atlas</div></div><div class='intro'>A quiet index of the pages, searches, and downloads you chose to keep.</div></header><form class='search' id='form'><input id='q' name='q' placeholder='检索标题、URL、域名、搜索词或下载文件' autocomplete='off'><button>检索</button></form><nav class='filters'><button data-type='all' class='active'>全部</button><button data-type='history'>浏览记录</button><button data-type='search'>搜索词</button><button data-type='download'>下载</button><button data-type='recent'>最近 7 天</button></nav><div class='meta' id='meta'>正在读取归档…</div><section class='grid' id='results'></section></main>
<script>let type='all';const q=document.querySelector('#q'),result=document.querySelector('#results'),meta=document.querySelector('#meta');function esc(v){return String(v??'').replace(/[&<>'\"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','\"':'&quot;'}[c]))}async function load(){const p=new URLSearchParams({q:q.value,type});const r=await fetch('/api/records?'+p);const d=await r.json();meta.textContent=`${d.count} 条记录 · ${d.db}`;result.innerHTML=d.records.length?d.records.map(x=>`<article class='item'><div class='tag'>${esc(x.kind)} · ${esc(x.id)}</div><h3>${esc(x.title||x.target||'未命名')}</h3><div class='url'>${esc(x.domain||x.target)}</div><div class='time'>${esc(x.time)}</div><a class='open' href='${esc(x.target)}' target='_blank' rel='noreferrer'>在浏览器中打开 ↗</a></article>`).join(''):'<div class="empty">没有匹配记录。试试更短的关键词。</div>'}document.querySelector('#form').addEventListener('submit',e=>{e.preventDefault();load()});document.querySelectorAll('.filters button').forEach(b=>b.addEventListener('click',()=>{document.querySelectorAll('.filters button').forEach(x=>x.classList.remove('active'));b.classList.add('active');type=b.dataset.type;load()}));load();</script></body></html>"""


def serve(db_path: Path | None = None, host: str = "127.0.0.1", port: int = 8765, open_browser: bool = True):
    archive_path = db_path

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def send_json(self, payload, status=200):
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status); self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

        def do_GET(self):
            parsed = urlparse(self.path)
            if parsed.path == "/":
                body = page_html().encode("utf-8"); self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body); return
            if parsed.path != "/api/records": self.send_error(404); return
            params = parse_qs(parsed.query); query = params.get("q", [""])[0]; record_type = params.get("type", ["all"])[0]
            if record_type == "recent": records = recent_records(db_path=archive_path, days=7, limit=100)
            elif query: records = search_records(query, db_path=archive_path, record_type=record_type, limit=100)
            else: records = recent_records(db_path=archive_path, days=36500, limit=100)
            self.send_json({"count": len(records), "db": str(archive_path or db.default_db_path()), "records": [_record_dict(x) for x in records]})

    server = ThreadingHTTPServer((host, port), Handler); url = f"http://{host}:{server.server_port}/"
    if open_browser: threading.Timer(0.2, lambda: webbrowser.open(url)).start()
    print(f"EdgeHist web: {url}")
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.server_close()
