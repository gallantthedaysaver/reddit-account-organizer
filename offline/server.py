"""Local-only organizer HTTP interface; no platform credentials or network calls."""
import argparse
import json
import os
import secrets
import sqlite3
import zipfile
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from . import core
from .inbox import Inbox

TOKEN = secrets.token_urlsafe(32)
ROOT = Path(__file__).resolve().parent

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass  # avoid logging personal queries or names
    def valid_host(self):
        return self.headers.get("Host","").lower() in {
            f"localhost:{self.server.server_port}", f"127.0.0.1:{self.server.server_port}",
            "localhost", "127.0.0.1"
        }
    def send_bytes(self, body, content_type, status=200, extra=None):
        self.send_response(status)
        self.send_header("Content-Type",content_type)
        self.send_header("Content-Length",str(len(body)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("X-Frame-Options","DENY")
        self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        for k,v in (extra or {}).items(): self.send_header(k,v)
        self.end_headers()
        self.wfile.write(body)
    def json(self, obj, status=200):
        self.send_bytes(json.dumps(obj,ensure_ascii=False).encode(),"application/json; charset=utf-8",status)
    def do_GET(self):
        if not self.valid_host(): return self.json({"error":"Local host only"},403)
        u=urlsplit(self.path)
        try:
            if u.path=="/":
                return self.send_bytes((ROOT/"index.html").read_bytes(),"text/html; charset=utf-8")
            if u.path in ("/ui.js","/style.css"):
                return self.send_bytes((ROOT/u.path[1:]).read_bytes(),"text/javascript; charset=utf-8" if u.path.endswith(".js") else "text/css; charset=utf-8")
            if u.path=="/health": return self.json({"ok":True,"version":"0.6.0"})
            with closing(core.connect(self.server.db_path)) as db:
                if u.path=="/api/state":
                    feeds=[dict(r) for r in db.execute("""SELECT feeds.*,COUNT(membership.entry_key) AS count FROM feeds LEFT JOIN membership ON feeds.id=membership.feed_id GROUP BY feeds.id ORDER BY name""")]
                    counts={r[0]:r[1] for r in db.execute("SELECT kind,COUNT(*) FROM items WHERE present=1 GROUP BY kind")}
                    history=[dict(r) for r in db.execute("SELECT * FROM imports ORDER BY id DESC LIMIT 20")]
                    return self.json({"token":TOKEN,"entries":core.entry_rows(db),"feeds":feeds,"counts":counts,"imports":history,"engagement_sources":[dict(r) for r in db.execute("SELECT * FROM engagement_sources ORDER BY source")]})
                if u.path=="/api/inbox":
                    rows=[dict(r) for r in db.execute("SELECT filename,received_at,outcome,detail FROM inbox_results ORDER BY rowid DESC LIMIT 10")]
                    count=db.execute("SELECT COUNT(*) FROM inbox_results").fetchone()[0]
                    return self.json({"enabled":bool(self.server.inbox),"count":count,"recent":rows})
                if u.path=="/api/items":
                    q=parse_qs(u.query); kind=q.get("kind",["saved post"])[0]
                    if kind not in ("saved post","saved comment","hidden post"): raise ValueError("Unknown item type")
                    decision=q.get("decision",[""])[0]; search=q.get("q",[""])[0][:200]
                    page=max(0,int(q.get("page",["0"])[0]))
                    sql=" WHERE kind=? AND present=1 AND (id LIKE ? OR url LIKE ? OR category LIKE ? OR notes LIKE ?)"
                    args=[kind]+["%"+search+"%"]*4
                    if decision: sql+=" AND decision=?"; args.append(decision)
                    count=db.execute("SELECT COUNT(*) FROM items"+sql,args).fetchone()[0]
                    rows=[dict(r) for r in db.execute("SELECT * FROM items"+sql+" ORDER BY id LIMIT 100 OFFSET ?",args+[page*100])]
                    return self.json({"count":count,"rows":rows})
                if u.path=="/export.csv":
                    return self.send_bytes(core.export_csv(db),"text/csv; charset=utf-8",extra={"Content-Disposition":'attachment; filename="reddit-organizer-inventory.csv"'})
            return self.json({"error":"Not found"},404)
        except (ValueError,sqlite3.Error):
            return self.json({"error":"Unable to load requested data"},400)
    def do_POST(self):
        if not self.valid_host() or self.headers.get("X-Organizer-Token")!=TOKEN:
            return self.json({"error":"Invalid local session"},403)
        origin=self.headers.get("Origin")
        if origin and origin!=f"http://{self.headers.get('Host')}":
            return self.json({"error":"Cross-origin request blocked"},403)
        u=urlsplit(self.path)
        try:
            length=int(self.headers.get("Content-Length","0"))
            if not 0<length<=core.MAX_UPLOAD:
                return self.json({"error":"Upload must be between 1 byte and 50 MiB"},413)
            data=self.rfile.read(length)
            if len(data)!=length: raise ValueError("Incomplete request")
            with closing(core.connect(self.server.db_path)) as db:
                if u.path=="/api/import":
                    source=parse_qs(u.query).get("source",[""])[0]
                    return self.json(core.import_data(db,data,source))
                if length>(1048576 if u.path=="/api/bulk" else 65536): raise ValueError("Request too large")
                payload=json.loads(data)
                if not isinstance(payload,dict): raise ValueError("Expected object")
                if u.path=="/api/entry":
                    core.update_entry(db,payload["key"],payload)
                    return self.json({"ok":True})
                if u.path=="/api/bulk":
                    return self.json({"updated":core.bulk_update(db,payload)})
                if u.path=="/api/item":
                    core.update_item(db,payload["kind"],payload["id"],payload)
                    return self.json({"ok":True})
            return self.json({"error":"Not found"},404)
        except (ValueError,KeyError,TypeError,AttributeError,UnicodeError,zipfile.BadZipFile,sqlite3.Error):
            return self.json({"error":"Import or update failed. Verify the file format and review values; no partial changes were applied."},400)

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--host",default="127.0.0.1")
    p.add_argument("--port",type=int,default=8788)
    p.add_argument("--db",default=os.getenv("ORGANIZER_DB","data/organizer.sqlite3"))
    p.add_argument("--inbox",default=os.getenv("ORGANIZER_INBOX",""))
    a=p.parse_args()
    Path(a.db).parent.mkdir(parents=True,exist_ok=True)
    with closing(core.connect(a.db)): pass
    server=ThreadingHTTPServer((a.host,a.port),Handler)
    server.db_path=a.db
    server.inbox=None
    if a.inbox:
        if not Path(a.inbox).is_dir():
            raise SystemExit("Configured activity inbox directory does not exist")
        server.inbox=Inbox(a.inbox,a.db)
        server.inbox.start()
    print(f"Offline organizer listening on port {a.port}",flush=True)
    server.serve_forever()
if __name__=="__main__": main()
