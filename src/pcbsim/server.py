"""Servidor local da bancada: serve a página e envia os eventos por SSE."""

from __future__ import annotations

import json
import queue
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources

from .sim import Evento, Simulacao


def serve(sim: Simulacao, host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    clients: list[queue.Queue] = []
    lock = threading.Lock()

    def broadcast(ev: Evento) -> None:
        msg = json.dumps({"t": ev.t, "tipo": ev.tipo, "dados": ev.dados}, ensure_ascii=False)
        with lock:
            for q in clients:
                q.put(msg)

    sim.listeners.append(broadcast)
    page = resources.files("pcbsim").joinpath("ui/index.html").read_bytes()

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
            if self.path in ("/", "/index.html"):
                self._send(200, page, "text/html; charset=utf-8")
            elif self.path == "/estado":
                body = json.dumps(sim.snapshot(), ensure_ascii=False).encode()
                self._send(200, body, "application/json; charset=utf-8")
            elif self.path == "/eventos":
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
