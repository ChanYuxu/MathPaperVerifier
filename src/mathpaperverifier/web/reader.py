"""Single-run lightweight reader and committed-snapshot downloads."""
import hashlib
import json
import os

from ..core.contracts import digest, load_json, require, write_json
from ..core.store import Store
from .transport import local_request, stream_changes


def make_observer(run, host, port, *, home=None, read_only=False, follow=False, supplement=None):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import parse_qs, urlsplit
    from ..presentation import page, projection
    from ..readmodel import reader_response
    import threading
    from .media import MediaIndex
    reader_cache, light_cache, cache_lock = {}, {}, threading.Lock()
    media = MediaIndex(run)
    from ..assistant import ReaderService
    reader_service = ReaderService(run)
    require(host in {"127.0.0.1", "localhost", "::1"}, "This observer serves localhost only.")
    class Handler(BaseHTTPRequestHandler):
        def handle(self):
            # Closed tabs abort large media transfers and event streams.
            try:
                return super().handle()
            except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):
                self.close_connection=True

        def do_GET(self):
            if hasattr(self,"server") and not local_request(self):
                self.send_error(403, "Loopback observer only")
                return
            route = urlsplit(self.path).path
            etag = None
            if read_only and route not in {"/", "/api/status","/api/reader","/api/timing","/api/resources","/api/events",
                                            "/report.html","/lean-project.zip","/release.json","/verification.zip","/candidate.zip","/review-source.zip"} and not route.startswith("/api/media/") and not (follow and route=="/api/draft"):
                self.send_error(403, "This historical task is read-only")
                return
            if route == "/api/events":
                return stream_changes(self, run)
            if route.startswith("/api/assistant/"):
                try:
                    payload = json.dumps(reader_service.status(route.rsplit("/", 1)[1]), ensure_ascii=False).encode()
                    content_type = "application/json"
                except (ValueError, OSError):
                    self.send_error(404, "Reader question unavailable")
                    return
            elif route == "/api/annotations":
                binding = parse_qs(urlsplit(self.path).query).get("binding", [None])[0]
                try:
                    payload = json.dumps(reader_service.annotations(binding), ensure_ascii=False).encode()
                    content_type = "application/json"
                except ValueError:
                    self.send_error(409, "Evidence version changed")
                    return
            elif route == "/api/status":
                state=projection(run)
                if read_only:
                    state["read_only"]=True
                    state["following"]=follow
                if home:
                    state["workbench"]=home
                payload, content_type = json.dumps(state, ensure_ascii=False).encode(), "application/json"
                # Heartbeat and elapsed times can change without a new event.
                etag = '"' + hashlib.sha256(payload).hexdigest() + '"'
                if self.headers.get("If-None-Match") == etag:
                    self.send_response(304)
                    self.send_header("ETag", etag)
                    self.end_headers()
                    return
            elif route == "/api/draft":
                from .drafts import preview
                args = parse_qs(urlsplit(self.path).query)
                try:
                    value = preview(run,args.get("attempt",[None])[0],args.get("key",[None])[0])
                    payload, content_type = json.dumps(value,ensure_ascii=False).encode(), "application/json"
                except (OSError, ValueError):
                    self.send_error(409, "Draft unavailable or changed")
                    return
            elif route == "/api/resources":
                from ..monitoring import sample
                payload, content_type = json.dumps(sample(run), ensure_ascii=False).encode(), "application/json"
            elif route == "/api/timing":
                from ..runtime.timing import timeline
                payload, content_type = json.dumps(timeline(run), ensure_ascii=False).encode(), "application/json"
            elif route == "/":
                state=projection(run)
                if read_only:
                    state["read_only"]=True
                    state["following"]=follow
                if home:
                    state["workbench"]=home
                payload, content_type = page(state, live=True, follow=follow).encode(), "text/html; charset=utf-8"
            elif route.startswith("/api/media/"):
                try:
                    with cache_lock:
                        payload, content_type = media.get(route)
                except (OSError, ValueError, KeyError):
                    self.send_error(409, "The page is no longer available in the selected version")
                    return
            elif route == "/api/reader":
                binding = parse_qs(urlsplit(self.path).query).get("binding", [None])[0]
                try:
                    with cache_lock:
                        if parse_qs(urlsplit(self.path).query).get("media") == ["lazy"]:
                            payload = reader_response(run, binding, light_cache, media=media, supplement=supplement)
                        else:
                            payload = reader_response(run, binding, reader_cache, supplement=supplement)
                except (ValueError, OSError):
                    self.send_error(409, "Reader evidence changed or failed verification")
                    return
                content_type = "application/json"
            elif route == "/review-source.zip":
                from ..pipeline.review_source import archive
                try:
                    binding=parse_qs(urlsplit(self.path).query).get("binding",[None])[0]
                    payload=archive(run,binding)
                    content_type="application/zip"
                except (OSError,ValueError,KeyError,TypeError):
                    self.send_error(409,"Select a current, checked reading project.")
                    return
            elif route in {"/report.html", "/lean-project.zip", "/verification.zip", "/release.json", "/candidate.zip"}:
                from ..pipeline.bundles import verified_file
                key="candidate_snapshot" if route=="/candidate.zip" else "delivery"
                record=Store(run).completed(only={key}).get(key)
                if not record:
                    self.send_error(404,"No such committed file")
                    return
                binding=parse_qs(urlsplit(self.path).query).get("binding",[None])[0]
                if binding is not None and binding!=record["manifest"]["sha256"]:
                    self.send_error(409,"The chosen edition changed")
                    return
                name=route[1:]
                try:
                    payload=verified_file(record,name).read_bytes()
                    require(hashlib.sha256(payload).hexdigest()==record["manifest"]["files"][name]["sha256"],
                            "Download changed during reading.")
                except (OSError,ValueError):
                    self.send_error(409,"File unavailable or changed")
                    return
                content_type={"json":"application/json","zip":"application/zip","html":"text/html; charset=utf-8"}[name.split(".")[-1]]
            else:
                self.send_error(404)
                return
            self.send_response(200)
            if etag:
                self.send_header("ETag", etag)
            if route in {"/report.html","/lean-project.zip","/verification.zip","/candidate.zip","/review-source.zip","/release.json"}:
                self.send_header("Content-Disposition",'attachment; filename="'+route[1:]+'"')
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("X-Frame-Options","DENY")
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "private, max-age=3600, immutable" if route.startswith("/api/media/") else "no-store")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        def do_POST(self):
            if read_only or not local_request(self, write=True):
                self.send_error(403, "Use this local observer's origin")
                return
            code = 200
            try:
                size = int(self.headers.get("Content-Length", "0"))
                require(0 < size <= 180000 and self.headers.get_content_type() == "application/json", "Use a bounded JSON request.")
                value = json.loads(self.rfile.read(size))
                route = urlsplit(self.path).path
                if route == "/api/assistant":
                    result = reader_service.submit(value); code = 202
                elif route == "/api/assistant/cancel":
                    result = reader_service.cancel()
                elif route == "/api/annotations":
                    result = reader_service.annotate(value)
                else:
                    self.send_error(404); return
            except (ValueError, OSError, KeyError, TypeError) as error:
                code, result = 422, {"error": str(error)}
            payload = json.dumps(result, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers(); self.wfile.write(payload)
        def log_message(self, *_):
            pass
    if host=="::1":
        import socket
        class IPv6Observer(ThreadingHTTPServer):
            address_family=socket.AF_INET6
        server=IPv6Observer((host,port),Handler)
    else:
        server = ThreadingHTTPServer((host, port), Handler)
    server.reader_service=reader_service
    return server


def serve(run,host,port,*,observe_only=False,refresh_navigation=False):
    import threading
    if observe_only:
        require((run/"state.sqlite3").is_file() and
                digest(load_json(run/"request.json"))==load_json(run/"bindings.json")["request_sha256"],
                "A bound run is required for live observation.")
    require(not refresh_navigation or observe_only, "Use --observe-only to refresh historical navigation.")
    from ..pipeline.navigation import refresh_navigation as render_index
    supplement = render_index(run) if refresh_navigation else None
    server=make_observer(run,host,port,read_only=observe_only,follow=observe_only,supplement=supplement)
    reader_service=server.reader_service
    host="[::1]" if host=="::1" else host

    import signal
    previous = {}
    if threading.current_thread() is threading.main_thread():
        for sig in (signal.SIGTERM, signal.SIGINT):
            previous[sig] = signal.getsignal(sig)
            signal.signal(sig, lambda *_: threading.Thread(target=server.shutdown, daemon=True).start())
    connection = {"pid": os.getpid(), "url": f"http://{host}:{server.server_port}/"}
    if not observe_only:
        write_json(run / "server.json", connection)
    print(json.dumps(connection), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        reader_service.shutdown()
        server.server_close()
        for sig, handler in previous.items():
            signal.signal(sig, handler)


