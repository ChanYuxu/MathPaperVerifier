"""Local request boundary and inexpensive invalidations for the live reader."""
import time


def local_request(handler, *, write=False):
    port = handler.server.server_port
    host = handler.headers.get("Host","")
    if host not in {f"127.0.0.1:{port}",f"localhost:{port}",f"[::1]:{port}"}:
        return False
    origin=handler.headers.get("Origin")
    if origin and origin!="http://"+host:
        return False
    if handler.headers.get("Sec-Fetch-Site")=="cross-site" and handler.headers.get("Sec-Fetch-Mode")!="navigate":
        return False
    return not write or (origin is not None and handler.headers.get("Content-Type","").split(";")[0]=="application/json")


def stream_changes(handler, run):
    # The event carries no private proof data. A reconnect revalidates state and
    # the bound, cached reader independently, including when a previous GET failed.
    handler.send_response(200)
    handler.send_header("Content-Type","text/event-stream; charset=utf-8")
    handler.send_header("Cache-Control","no-store")
    handler.send_header("X-Accel-Buffering","no")
    handler.end_headers()
    try:
        handler.wfile.write(b"retry: 2500\n\n")
        observed=None
        last_ping=0.0
        while True:
            try:
                fingerprint=(run/"status.json").stat().st_mtime_ns
            except FileNotFoundError:
                fingerprint=0
            now=time.monotonic()
            if fingerprint!=observed:
                observed=fingerprint
                handler.wfile.write(f"id: {observed}\ndata: {observed}\n\n".encode())
                last_ping=now
                handler.wfile.flush()
            elif now-last_ping>12:
                handler.wfile.write(b": keep-alive\n\n")
                last_ping=now
                handler.wfile.flush()
            time.sleep(.8)
    except (ConnectionError,TimeoutError,OSError):
        return
