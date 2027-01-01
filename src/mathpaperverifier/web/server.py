"""No model calls until the operator explicitly starts a prepared task."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
import json
import secrets
import signal
import threading

from ..core.contracts import require, load_json, parse_json
from ..core.store import Store
from ..project import DEFAULT_CODEX
from ..readmodel import selection
from .workspace import Workspace
from .transport import local_request

ASSETS = Path(__file__).resolve().parents[1]/"assets"


def make_server(workspace, port):
    secret=secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        def send(self,value,code=200,media="application/json"):
            content=(json.dumps(value,ensure_ascii=False).encode() if media=="application/json" else value)
            self.send_response(code)
            self.send_header("Content-Type",media+"; charset=utf-8")
            self.send_header("Content-Length",str(len(content)))
            self.send_header("Cache-Control","no-store")
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("X-Frame-Options","DENY")
            self.send_header("Content-Security-Policy",
                "default-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'; img-src 'self' data:")
            self.end_headers()
            self.wfile.write(content)

        def do_GET(self):
            if not local_request(self):
                return self.send({"error":"Use this local workbench."},403)
            query=urlsplit(self.path)
            route=query.path
            if route in {"/","/workbench.css","/workbench.js","/ui.js","/theme.css"}:
                target=route[1:] or "workbench.html"
                return self.send((ASSETS/target).read_bytes(),media={".html":"text/html",".css":"text/css",
                                  ".js":"application/javascript"}[Path(target).suffix])
            if route=="/api/tasks":
                return self.send({"tasks":workspace.listing(),"defaults":DEFAULT_CODEX,"token":secret})
            if route=="/api/items":
                try:
                    run=workspace.get(parse_qs(query.query).get("id",[""])[0])
                    binding=selection(run)[2]
                    saved=Store(run).completed(only={"inventory","interface_checks"})
                    inventory=saved.get("inventory",{}).get("result",{}).get("data",{})
                    nodes=inventory.get("nodes",[])
                    require(selection(run)[2]==binding,"Evidence changed while reading.")
                    return self.send({"binding":binding,"eligible":"interface_checks" in saved,
                        "items":[{k:n.get(k) for k in ("id","kind","label","tex_label","printed_number")} for n in nodes]})
                except (ValueError,KeyError,OSError) as exc:
                    return self.send({"error":str(exc)},409)
            return self.send({"error":"Unknown route."},404)

        def do_POST(self):
            if not local_request(self,write=True) or not secrets.compare_digest(self.headers.get("X-Task-Key",""),secret):
                return self.send({"error":"Use this local workbench."},403)
            route=urlsplit(self.path).path
            operations={"/api/prepare":workspace.prepare,"/api/recheck":workspace.recheck,"/api/control":workspace.control}
            if route not in operations:
                return self.send({"error":"Unknown route."},404)
            try:
                length=int(self.headers.get("Content-Length","0"))
                require(0<length<=(16384 if route=="/api/control" else 64*1024**2),"Invalid or too large request.")
                self.connection.settimeout(60)
                data=parse_json(self.rfile.read(length).decode())
                require(isinstance(data,dict),"Expected a single JSON object.")
                return self.send(operations[route](data))
            except (ValueError,KeyError,TypeError,AttributeError,RuntimeError,OSError,OverflowError) as exc:
                return self.send({"error":str(exc)[:900]},422)

        def log_message(self,*_):
            pass

    server=ThreadingHTTPServer(("127.0.0.1",port),Handler)
    workspace.url="http://127.0.0.1:%d/"%server.server_port
    return server


def serve_workbench(home, include, port):
    ws=Workspace(home,include)
    server=make_server(ws,port)
    signals={}
    if threading.current_thread() is threading.main_thread():
        for sig in (signal.SIGINT, signal.SIGTERM):
            signals[sig]=signal.signal(sig,lambda *_: threading.Thread(target=server.shutdown,daemon=True).start())
    print(json.dumps({"url":ws.url,"tasks":len(ws.runs)},ensure_ascii=False),flush=True)
    try:
        server.serve_forever()
    finally:
        ws.close()
        server.server_close()
        for sig,handler in signals.items():
            signal.signal(sig,handler)
