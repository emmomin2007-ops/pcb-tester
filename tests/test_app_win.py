"""Arranque como aplicação do Windows (app_win.py): ferramentas da aplicação, registo e uma só janela.

Os testes que mexem no Windows só existem no Windows, sem testes saltados nos outros sistemas."""

import os
import sys
import threading
import time
import types
from pathlib import Path

from pcbsim import app_win, inicio, janela, plataforma


VARIAVEIS = ("PCBSIM_QEMU", "PCBSIM_PIO", "PCBSIM_ARDUINO_CLI", "PCBSIM_NGSPICE", "PCBSIM_NGSPICE_CM", "SPICE_SCRIPTS", "PCBSIM_RENODE")


def _sem_variaveis(monkeypatch) -> None:
    """Tira as variáveis das ferramentas, e o monkeypatch repõe no fim o que o teste lhes fizer."""
    for nome in (*VARIAVEIS, "PYTHONHOME"):
        monkeypatch.setenv(nome, "")
        monkeypatch.delenv(nome)
    monkeypatch.setenv("PATH", os.environ.get("PATH", ""))


def test_fora_da_aplicacao_nao_ha_recursos(monkeypatch):
    # O módulo importa-se em qualquer sistema (o renode.py faz o mesmo com o app_mac).
    assert app_win.recursos() is None
    assert app_win.REGISTO.name == "pcbsim.log" and app_win.REGISTO.parent.name == "Logs"
    _sem_variaveis(monkeypatch)
    caminho = os.environ["PATH"]
    os.environ["PYTHONHOME"] = "o-do-lancador"
    app_win.preparar_ambiente()  # fora da aplicação só tira o PYTHONHOME do lançador
    assert "PYTHONHOME" not in os.environ and os.environ["PATH"] == caminho
    assert not any(nome in os.environ for nome in VARIAVEIS)


def _aplicacao(tmp_path: Path) -> Path:
    """Uma pasta de aplicação a fingir: PCBSim/python/python.exe e as ferramentas."""
    app = tmp_path / "PCBSim"
    ferramentas = ["qemu/bin/qemu-system-xtensa.exe", "bin/pio.exe", "bin/arduino-cli.exe", "ngspice/bin/ngspice.dll",
                   "ngspice/lib/ngspice/analog.cm", "ngspice/share/ngspice/scripts/spinit"]
    for f in ["python/python.exe", "python/pythonw.exe"] + ["ferramentas/" + f for f in ferramentas]:
        (app / f).parent.mkdir(parents=True, exist_ok=True)
        (app / f).write_bytes(b"")
    return app


def test_dentro_da_aplicacao_usam_se_as_ferramentas_dela(tmp_path, monkeypatch):
    app = _aplicacao(tmp_path)
    monkeypatch.setattr(sys, "executable", str(app / "python" / "pythonw.exe"))
    _sem_variaveis(monkeypatch)
    monkeypatch.setenv("PCBSIM_ARDUINO_CLI", "o-do-utilizador")  # o que o utilizador escolheu fica
    assert app_win.recursos() == app.resolve()
    app_win.preparar_ambiente()
    f = app.resolve() / "ferramentas"
    assert os.environ["PCBSIM_QEMU"] == str(f / "qemu" / "bin" / "qemu-system-xtensa.exe")
    assert os.environ["PCBSIM_PIO"] == str(f / "bin" / "pio.exe")
    assert os.environ["PCBSIM_NGSPICE"] == str(f / "ngspice" / "bin" / "ngspice.dll")
    assert os.environ["PCBSIM_NGSPICE_CM"] == str(f / "ngspice" / "lib" / "ngspice")
    assert os.environ["SPICE_SCRIPTS"] == str(f / "ngspice" / "share" / "ngspice" / "scripts")
    assert os.environ["PCBSIM_ARDUINO_CLI"] == "o-do-utilizador" and "PCBSIM_RENODE" not in os.environ
    assert os.environ["PATH"].split(os.pathsep)[0] == str(f / "bin")
    # o lançador que embute o Python fica na pasta da aplicação: é a mesma aplicação
    monkeypatch.setattr(sys, "executable", str(app / "PCBSim.exe"))
    assert app_win.recursos() == app.resolve()
    if os.name == "nt":  # o servidor MCP da aplicação arranca com o Python de consola que ela traz
        assert plataforma.python_de_consola() == str(app / "python" / "python.exe")


class _Janela:
    """Uma janela a fingir que sabe o endereço que mostra, como a do pywebview."""

    def __init__(self, atual):
        self.atual, self.urls = atual, []

    def get_current_url(self):
        return self.atual

    def load_url(self, url):
        self.urls.append(url)
        self.atual = url


def test_outro_ficheiro_com_um_projeto_a_vista_tem_de_mudar_o_endereco():
    # O endereço da página do projeto é sempre o mesmo, e o WebView2 (Windows) não volta a carregar um
    # endereço igual ao que já mostra: a janela ficava com o projeto anterior.
    api = janela.Api(types.SimpleNamespace(abrir=lambda caminho: "http://projeto/"), inicio.Estado())
    api._win = w = _Janela("http://inicio/")
    api._abrir_ficheiro("a.pcb_sim")  # vinha do Início: o endereço já é outro
    api._abrir_ficheiro("b.pcb_sim")
    api._abrir_ficheiro("c.pcb_sim")
    assert w.urls == ["http://projeto/", "http://projeto/?aberto=1", "http://projeto/?aberto=2"]


if os.name == "nt":

    def test_no_windows_a_segunda_copia_entrega_o_ficheiro_a_primeira():
        canal = rf"\\.\pipe\pcbsim-teste-{os.getpid()}-{time.monotonic_ns()}"
        assert app_win.entregar("C:/a.pcb_sim", canal) is False  # ainda não há nenhum pcbsim aberto
        recebidos, chegou = [], threading.Event()

        def ao_receber(alvo):
            recebidos.append(alvo)
            chegou.set()

        escuta = app_win.escutar(ao_receber, canal)
        try:
            assert escuta is not None
            assert app_win.escutar(ao_receber, canal) is None  # só a primeira cópia escuta
            for alvo in ("C:/Os meus projetos/Ângela Ω.pcb_sim", None):  # com ficheiro, e só "vem para a frente"
                chegou.clear()
                assert app_win.entregar(alvo, canal) is True
                assert chegou.wait(10)
            assert recebidos == ["C:/Os meus projetos/Ângela Ω.pcb_sim", ""]
        finally:
            escuta.close()

    def test_no_windows_o_registo_fica_em_localappdata(tmp_path, monkeypatch):
        assert app_win.REGISTO == Path(os.environ["LOCALAPPDATA"]) / "pcbsim" / "Logs" / "pcbsim.log"
        monkeypatch.setattr(app_win, "REGISTO", tmp_path / "Logs" / "pcbsim.log")
        antes = sys.stdout, sys.stderr
        try:
            app_win._redirecionar()
            print("olá do pcbsim, 4,7 kΩ")
            registo = sys.stdout.f
        finally:
            sys.stdout, sys.stderr = antes
        registo.close()
        assert "olá do pcbsim, 4,7 kΩ" in (tmp_path / "Logs" / "pcbsim.log").read_text(encoding="utf-8")

    def test_no_windows_a_linha_de_comandos_da_aplicacao_usa_as_ferramentas_dela(tmp_path, monkeypatch, capsys):
        # O `pcbsim mcp` que o Claude Desktop arranca é o python.exe da aplicação: tem de ver o QEMU e o pio dela.
        from pcbsim import cli

        app = _aplicacao(tmp_path)
        monkeypatch.setattr(sys, "executable", str(app / "python" / "python.exe"))
        _sem_variaveis(monkeypatch)
        try:
            cli.main(["--version"])
        except SystemExit:
            pass
        assert "pcbsim" in capsys.readouterr().out
        assert os.environ["PCBSIM_QEMU"] == str(app.resolve() / "ferramentas" / "qemu" / "bin" / "qemu-system-xtensa.exe")
        assert os.environ["PCBSIM_PIO"] == str(app.resolve() / "ferramentas" / "bin" / "pio.exe")

    def test_no_windows_o_canal_e_do_utilizador_e_a_janela_e_deste_processo():
        assert app_win._canal().startswith("\\\\.\\pipe\\pcbsim-app-") and " " not in app_win._canal()
        assert app_win._janela_do_processo() == 0  # nos testes não há janela
        app_win.para_a_frente()  # sem janela não faz nada
        assert plataforma.tem_webview2() in (True, False)
