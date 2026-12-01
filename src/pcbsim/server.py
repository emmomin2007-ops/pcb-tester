"""Servidor interno da app: serve a interface, a geometria da placa e os eventos (SSE).

Só escuta em 127.0.0.1. A janela da app (pywebview) liga-se aqui; não há browser.
"""

from __future__ import annotations

import json
import mimetypes
import queue
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources

from .sim import Evento, Simulacao

STATIC = {
    "/": "ui/app.html",
    "/app.html": "ui/app.html",
    "/app.js": "ui/app.js",
    "/vendor/three.module.min.js": "ui/vendor/three.module.min.js",
    "/vendor/OrbitControls.js": "ui/vendor/OrbitControls.js",
}


def serve(sim: Simulacao, host: str = "127.0.0.1", port: int = 0) -> ThreadingHTTPServer:
    clients: list[queue.Queue] = []
    lock = threading.Lock()

    def broadcast(ev: Evento) -> None:
        msg = json.dumps({"t": ev.t, "tipo": ev.tipo, "dados": ev.dados}, ensure_ascii=False)
        with lock:
            for q in clients:
                q.put(msg)

    sim.listeners.append(broadcast)
    pkg = resources.files("pcbsim")
    placa_json = json.dumps(sim.placa or {}, ensure_ascii=False).encode()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # silencioso
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path in STATIC:
                rel = STATIC[path]
                ctype = mimetypes.guess_type(rel)[0] or "application/octet-stream"
                if ctype in ("text/javascript", "application/javascript"):
                    ctype = "text/javascript"
                self._send(200, pkg.joinpath(rel).read_bytes(), f"{ctype}; charset=utf-8")
            elif path == "/estado":
                body = json.dumps(sim.snapshot(), ensure_ascii=False).encode()
                self._send(200, body, "application/json; charset=utf-8")
            elif path == "/placa":
                self._send(200, placa_json, "application/json; charset=utf-8")
            elif path == "/eventos":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                q: queue.Queue = queue.Queue()
                with lock:
                    clients.append(q)
                try:
                    while True:
                        try:
                            msg = q.get(timeout=15)
                            self.wfile.write(f"data: {msg}\n\n".encode())
                        except queue.Empty:
                            self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    pass
                finally:
                    with lock:
                        clients.remove(q)
            else:
                self._send(404, b"nao encontrado", "text/plain")

    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd
