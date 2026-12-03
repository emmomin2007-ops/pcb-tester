"""Página Início da app: a lista dos projetos, importar do KiCad e abrir um .pcb_sim.

A página é a página inicial do OrcaSlicer (ui/orca/, AGPL-3.0) ligada ao pcbsim por
ui/ponte.js: as mensagens que lá iam para o C++ vêm para este servidor.

`pcbsim inicio` abre esta janela (pywebview). Escolhido um projeto, a janela fecha e
o processo passa ao `pcbsim simular <ficheiro>` (num processo novo, como o
"Abrir…" da janela da simulação). O botão Início da simulação faz o caminho
inverso.

O servidor só escuta em 127.0.0.1 e só aceita POST com JSON (um site qualquer não
consegue enviar application/json para aqui sem CORS, que nunca damos).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import __version__, espaco, estaticos

ESTATICOS = {
    "/": "ui/inicio.html",
    "/inicio.html": "ui/inicio.html",
    "/inicio.css": "ui/inicio.css",
    "/ponte.js": "ui/ponte.js",
}


class Estado:
    """O que a janela decidiu: o .pcb_sim a abrir (ou nada, se fechou)."""

    def __init__(self):
        self.abrir: str | None = None
        self.lock = threading.Lock()
        self.ao_abrir = None  # callback: fecha a janela


def _publico(esp: espaco.Espaco) -> dict:
    return {
        "projetos": esp.listar(),
        "preferencias": {"tema": esp.preferencias.get("tema", "escuro")},
        "raiz": str(espaco.raiz()),
        "versao": __version__,
    }


def servir(estado: Estado, host: str = "127.0.0.1", port: int = 0) -> ThreadingHTTPServer:
    ficheiros = estaticos.tabela(ESTATICOS)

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

        def _json(self, code: int, obj) -> None:
            self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8")

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path in ficheiros:
                rel = ficheiros[path]
                corpo = estaticos.ler(rel)
                if rel.endswith(".html"):
                    corpo = estaticos.com_tema(corpo)
                self._send(200, corpo, estaticos.tipo(rel))
            elif path == "/projetos":
                try:
                    self._json(200, _publico(espaco.Espaco.carregar()))
                except espaco.ErroEspaco as e:
                    self._json(500, {"erro": str(e)})
            elif path.startswith("/miniatura/"):
                pid = path.rsplit("/", 1)[1]
                try:
                    p = espaco.Espaco.carregar().projeto(pid)
                except espaco.ErroEspaco:
                    self._send(404, b"nao encontrado", "text/plain")
                    return
                svg = espaco.miniatura(p["placas"][0]["pcb_sim"])
                if svg is None:
                    self._send(404, b"sem miniatura", "text/plain")
                else:
                    self._send(200, svg.encode(), "image/svg+xml; charset=utf-8")
            else:
                self._send(404, b"nao encontrado", "text/plain")

        def do_POST(self):
            path = self.path.split("?", 1)[0]
            if not (self.headers.get("Content-Type") or "").startswith("application/json"):
                self._send(415, b"so JSON", "text/plain")
                return
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(min(n, 100_000)) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError
            except (ValueError, json.JSONDecodeError):
                self._json(400, {"erro": "pedido inválido"})
                return
            try:
                with estado.lock:
                    esp = espaco.Espaco.carregar()
                    resposta = self._acao(path, body, esp)
                    if resposta is None:
                        self._send(404, b"nao encontrado", "text/plain")
                        return
                    esp.guardar()
            except espaco.ErroEspaco as e:
                self._json(400, {"erro": str(e)})
                return
            except Exception as e:  # noqa: BLE001 — mostrar na janela em vez de falhar calado
                self._json(500, {"erro": f"{type(e).__name__}: {e}"})
                return
            self._json(200, {"ok": True, **resposta, **_publico(esp)})
            if path == "/abrir" and estado.ao_abrir is not None:
                estado.ao_abrir()

        def _acao(self, path: str, body: dict, esp: espaco.Espaco) -> dict | None:
            texto = lambda k: str(body.get(k) or "").strip()  # noqa: E731
            if path == "/importar-kicad":
                p = esp.importar_kicad(texto("pasta"), texto("firmware") or None, texto("nome") or None)
                return {"projeto": p["id"]}
            if path == "/importar-pcb_sim":
                p = esp.registar(texto("ficheiro"))
                return {"projeto": p["id"]}
            if path == "/renomear":
                esp.renomear(texto("id"), texto("nome"))
                return {}
            if path == "/remover":
                esp.remover(texto("id"))
                return {}
            if path == "/limpar":
                esp.projetos = []  # só a lista: os ficheiros ficam no disco
                return {}
            if path == "/tema":
                esp.definir_tema(texto("tema"))
                return {}
            if path == "/abrir":
                p = esp.projeto(texto("id"))
                f = Path(p["placas"][0]["pcb_sim"])
                if not f.exists():
                    raise espaco.ErroEspaco(f"{f} já não existe (foi movido ou apagado?)")
                esp.marcar_aberto(f)
                estado.abrir = str(f)
                return {"abrir": str(f)}
            return None

    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


class Api:
    """Funções da janela chamadas pelo JavaScript (pywebview js_api): diálogos do sistema."""

    def __init__(self, estado: Estado):
        self._estado, self._win = estado, None
        self.reabrir: str | None = None  # ficheiro aberto no Finder com a janela aberta (app_mac)

    def escolher_pasta(self, inicial: str = "") -> str:
        import webview

        r = self._win.create_file_dialog(webview.FOLDER_DIALOG, directory=inicial or str(Path.home()))
        return (r if isinstance(r, str) else r[0]) if r else ""

    def escolher_kicad(self) -> str:
        """Uma pasta, ou o .kicad_pro (no Finder é mais fácil escolher o ficheiro)."""
        import webview

        r = self._win.create_file_dialog(
            webview.OPEN_DIALOG, directory=str(Path.home()), file_types=("Projeto KiCad (*.kicad_pro;*.kicad_sch)", "Todos os ficheiros (*.*)")
        )
        return (r if isinstance(r, str) else r[0]) if r else ""

    def escolher_pcb_sim(self) -> str:
        import webview

        r = self._win.create_file_dialog(
            webview.OPEN_DIALOG, directory=str(espaco.raiz() if espaco.raiz().exists() else Path.home()), file_types=("Projeto pcbsim (*.pcb_sim)",)
        )
        return (r if isinstance(r, str) else r[0]) if r else ""

    def mostrar(self, caminho: str) -> bool:
        """Mostra o ficheiro no Finder (só caminhos de projetos da lista)."""
        esp = espaco.Espaco.carregar()
        if esp.por_ficheiro(Path(caminho)) is None or sys.platform != "darwin":
            return False
        subprocess.run(["open", "-R", caminho], check=False)
        return True


def abrir_janela(url: str, api: Api, tema: str) -> bool:
    try:
        import webview  # pywebview
    except ImportError:
        return False
    fundo = "#FFFFFF" if tema == "claro" else "#242428"  # --bg-color-sidebar do OrcaSlicer
    win = webview.create_window("pcbsim", url, width=1280, height=820, min_size=(900, 600), background_color=fundo, js_api=api)
    api._win = win
    api._estado.ao_abrir = lambda: threading.Timer(0.05, win.destroy).start()
    webview.start()
    return True


def main(execv=True) -> int:
    """Mostra o Início; ao escolher um projeto passa à simulação (num processo novo)."""
    estado = Estado()
    httpd = servir(estado)
    url = f"http://127.0.0.1:{httpd.server_address[1]}/"
    api = Api(estado)
    tema = espaco.Espaco.carregar().preferencias.get("tema", "escuro")
    try:
        if not abrir_janela(url, api, tema):
            print("A janela precisa do pywebview: pip install pywebview", file=sys.stderr)
            print(f"(Enquanto isso, o Início está em {url}; Ctrl+C para sair)")
            fim = threading.Event()
            estado.ao_abrir = fim.set
            try:
                fim.wait()
            except KeyboardInterrupt:
                return 0
    finally:
        httpd.shutdown()
    alvo = estado.abrir or api.reabrir
    if alvo is None:
        return 0
    if not execv:
        print(alvo)
        return 0
    os.execv(sys.executable, [sys.executable, "-m", "pcbsim", "simular", alvo])
    return 0  # não chega aqui
