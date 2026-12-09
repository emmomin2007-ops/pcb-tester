"""Ligações ao QEMU, vigia dos processos e nomes por sistema operativo (plataforma.py).

Os testes dos sockets unix só existem onde os há, e o do job object só no Windows: cada
sistema corre os que lhe dizem respeito, sem testes saltados.
"""

import os
import socket
import subprocess
import sys
import time

import pytest

from pcbsim import plataforma

TEM_UNIX = hasattr(socket, "AF_UNIX")


def test_nome_do_executavel():
    esperado = "qemu-system-xtensa.exe" if os.name == "nt" else "qemu-system-xtensa"
    assert plataforma.exe("qemu-system-xtensa") == esperado


def test_pasta_curta_existe_e_e_nova():
    a, b = plataforma.pasta_curta("pcbtst"), plataforma.pasta_curta("pcbtst")
    try:
        assert a != b and os.path.isdir(a) and os.path.isdir(b)
        if os.path.isdir("/tmp") and os.name != "nt":
            assert a.startswith("/tmp/")
    finally:
        os.rmdir(a)
        os.rmdir(b)


def test_no_windows_e_sempre_tcp(monkeypatch):
    monkeypatch.delenv("PCBSIM_LIGACAO", raising=False)
    assert plataforma.usa_tcp() == (not TEM_UNIX)
    monkeypatch.setenv("PCBSIM_LIGACAO", "tcp")
    assert plataforma.usa_tcp()


def test_ponto_tcp_o_pcbsim_escuta_e_o_qemu_liga_se(monkeypatch, tmp_path):
    monkeypatch.setenv("PCBSIM_LIGACAO", "tcp")
    p = plataforma.Ponto(tmp_path, "qmp")
    try:
        assert p.tcp and p.porta and p.caminho is None and str(p) == f"127.0.0.1:{p.porta}"
        # o QEMU liga-se sempre (sem server=on) e não junta bytes antes de enviar
        assert p.serie() == p.serie(esperar=True) == f"tcp:127.0.0.1:{p.porta},nodelay=on"
        assert p.chardev("pcbsim-usb") == f"socket,id=pcbsim-usb,host=127.0.0.1,port={p.porta},nodelay=on"
        assert p.tentar(0.01) is None  # ainda ninguém se ligou
        qemu = socket.create_connection(("127.0.0.1", p.porta), timeout=5)  # faz de QEMU
        s = p.ligar(5)
        try:
            assert s.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY)
            qemu.sendall(b'{"QMP": {}}\n')
            assert s.recv(100) == b'{"QMP": {}}\n'
            s.sendall(b"cont\n")
            assert qemu.recv(100) == b"cont\n"
        finally:
            s.close()
            qemu.close()
    finally:
        p.fechar()


def test_ponto_tcp_sem_ligacao_da_erro(monkeypatch, tmp_path):
    monkeypatch.setenv("PCBSIM_LIGACAO", "tcp")
    p = plataforma.Ponto(tmp_path, "uart0")
    try:
        t0 = time.monotonic()
        with pytest.raises(OSError, match="sem ligação ao QEMU"):
            p.ligar(0.2)
        assert time.monotonic() - t0 < 5
    finally:
        p.fechar()


if TEM_UNIX:  # macOS e Linux

    def test_ponto_unix_o_qemu_e_o_servidor(monkeypatch):
        monkeypatch.delenv("PCBSIM_LIGACAO", raising=False)
        pasta = plataforma.pasta_curta("pcbtst")
        p = plataforma.Ponto(pasta, "qmp")
        srv = socket.socket(socket.AF_UNIX)
        try:
            assert not p.tcp and p.porta is None and p.caminho == os.path.join(pasta, "qmp.sock")
            assert p.serie() == f"unix:{p.caminho},server=on,wait=off"
            assert p.serie(esperar=True) == f"unix:{p.caminho},server=on,wait=on"
            assert p.chardev("pcbsim-usb") == f"socket,id=pcbsim-usb,path={p.caminho},server=on,wait=off"
            assert p.tentar(0.01) is None  # o QEMU ainda não criou o socket
            srv.bind(p.caminho)  # faz de QEMU
            srv.listen(1)
            s = p.ligar(5)
            c, _ = srv.accept()
            try:
                c.sendall(b"ola\n")
                assert s.recv(10) == b"ola\n"
            finally:
                s.close()
                c.close()
            # um caminho já conhecido (o que o Qmp recebia antes) dá o mesmo ponto
            q = plataforma.Ponto.de_caminho(p.caminho)
            assert not q.tcp and q.serie() == p.serie()
        finally:
            srv.close()
            p.fechar()
            os.unlink(p.caminho)
            os.rmdir(pasta)

    def test_ponto_unix_a_escuta_para_o_qtest(monkeypatch):
        monkeypatch.delenv("PCBSIM_LIGACAO", raising=False)
        pasta = plataforma.pasta_curta("pcbtst")
        p = plataforma.Ponto(pasta, "qt", escuta=True)
        try:
            assert p.serie() == f"unix:{p.caminho}"  # o QEMU liga-se a nós
            assert p.chardev("x") == f"socket,id=x,path={p.caminho}"
            qemu = socket.socket(socket.AF_UNIX)  # faz de QEMU
            qemu.connect(p.caminho)
            s = p.ligar(5)
            try:
                qemu.sendall(b"OK\n")
                assert s.recv(10) == b"OK\n"
            finally:
                s.close()
                qemu.close()
        finally:
            p.fechar()
            os.unlink(p.caminho)
            os.rmdir(pasta)


def _vivo(pid: int) -> bool:
    if os.name == "nt":
        r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True, text=True, errors="replace")
        return f'"{pid}"' in r.stdout
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


if os.name == "nt":

    def test_vigiar_no_windows_o_filho_morre_com_o_pai():
        # Um processo "pcbsim" arranca um filho que fica a dormir, vigia-o e morre sem arrumar:
        # o filho tem de morrer também.
        pai = (
            "import os, subprocess, sys\n"
            "from pcbsim import plataforma\n"
            "filho = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
            "print(filho.pid, plataforma.vigiar(filho.pid), flush=True)\n"
            "os._exit(0)\n"
        )
        r = subprocess.run([sys.executable, "-c", pai], capture_output=True, text=True, timeout=60)
        pid, vigiado = r.stdout.split()
        assert vigiado == "True", r.stderr
        fim = time.monotonic() + 10
        while _vivo(int(pid)) and time.monotonic() < fim:
            time.sleep(0.1)
        assert not _vivo(int(pid))

else:

    def test_vigiar_fora_do_windows_nao_faz_nada():
        # No macOS e no Linux o vigia é o do QemuRunner (em sh).
        assert plataforma.vigiar(os.getpid()) is False


def test_vigiar_um_processo_que_nao_existe_nao_levanta_erro():
    assert plataforma.vigiar(0x7FFFFFF0) is False
