"""O que muda com o sistema operativo (plataforma.py): ligações ao QEMU e o registo dele,
vigia dos processos, texto em UTF-8, programas instalados e pastas.

Os testes dos sockets unix só existem onde os há, e os do Windows só no Windows: cada
sistema corre os que lhe dizem respeito, sem testes saltados.
"""

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from pcbsim import firmware, kicad, plataforma, qemu, servidor_mcp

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


def test_o_processador_a_desenhar_o_3d_nota_se_pelos_nucleos_ocupados():
    # Com placa gráfica, o processo que desenha a janela ocupa uma fração de um núcleo.
    assert not plataforma._desenha_com_o_processador(0.4, 4) and not plataforma._desenha_com_o_processador(1.0, 8)
    # Sem ela ocupa os que houver (3,7 de 4 na máquina dos testes da janela).
    assert plataforma._desenha_com_o_processador(3.7, 4) and plataforma._desenha_com_o_processador(1.8, 2)
    assert plataforma._desenha_com_o_processador(0.9, 1) and not plataforma._desenha_com_o_processador(0.5, 1)
    # O desenho fica com a prioridade com que o pcbsim arrancou (no máximo a normal); a simulação, um degrau acima.
    ocioso, abaixo, normal, acima, alta = plataforma._CLASSES
    assert plataforma._classes_com_o_processador_a_desenhar(normal) == (normal, acima)
    assert plataforma._classes_com_o_processador_a_desenhar(abaixo) == (abaixo, normal)
    assert plataforma._classes_com_o_processador_a_desenhar(ocioso) == (ocioso, abaixo)
    assert plataforma._classes_com_o_processador_a_desenhar(acima) == (normal, acima)
    assert plataforma._classes_com_o_processador_a_desenhar(alta) == (normal, alta)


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


# --- o registo do QEMU ----------------------------------------------------------------------

# Faz de QEMU: escreve o registo onde o -D manda (sem -D, no stderr), e um erro no stderr.
_QEMU_A_FINGIR = (
    "import sys\n"
    "f = open(sys.argv[sys.argv.index('-D') + 1], 'w') if '-D' in sys.argv else sys.stderr\n"
    "for i in range(3):\n"
    "    f.write(f\"memory_region_ops_write cpu 0 addr 0x{i} value 0x1 size 4 name 'esp32.gpio'\\n\")\n"
    "    f.flush()\n"
    "f.write('pcbsim-passo 1 1000000\\n')\n"
    "f.flush()\n"
    "print('erro do qemu', file=sys.stderr, flush=True)\n"
)
_RASTO = [f"memory_region_ops_write cpu 0 addr 0x{i} value 0x1 size 4 name 'esp32.gpio'\n" for i in range(3)] + ["pcbsim-passo 1 1000000\n"]


def _qemu_a_fingir(registo):
    return subprocess.Popen([sys.executable, "-c", _QEMU_A_FINGIR, *registo.args()], stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, errors="replace")


if os.name == "nt":

    def test_registo_no_windows_vem_por_um_pipe_com_nome(monkeypatch):
        monkeypatch.delenv("PCBSIM_REGISTO", raising=False)
        r = plataforma.Registo()
        assert r.separado and r.nome.startswith("\\\\.\\pipe\\pcbsim-registo-") and r.args() == ["-D", r.nome]
        proc = _qemu_a_fingir(r)
        try:
            linhas = r.linhas(proc)
            assert linhas is not proc.stderr
            assert list(linhas) == _RASTO  # as mesmas linhas, pela mesma ordem, até o QEMU fechar
            linhas.close()
            assert proc.stderr.read() == "erro do qemu\n"  # o stderr fica só com os erros
        finally:
            proc.wait(10)
            r.fechar()

    def test_registo_no_windows_pelo_stderr_a_pedido(monkeypatch):
        monkeypatch.setenv("PCBSIM_REGISTO", "stderr")
        r = plataforma.Registo()
        assert not r.separado and r.args() == []
        proc = _qemu_a_fingir(r)
        try:
            assert r.linhas(proc) is proc.stderr and list(proc.stderr) == _RASTO + ["erro do qemu\n"]
        finally:
            proc.wait(10)

    def test_registo_que_ninguem_leu_fecha_se():
        r = plataforma.Registo()
        r.fechar()
        r.fechar()
        with pytest.raises(OSError):
            open(r.nome, "w")  # o pipe já não existe

else:

    def test_registo_fora_do_windows_e_o_stderr(monkeypatch):
        monkeypatch.delenv("PCBSIM_REGISTO", raising=False)
        r = plataforma.Registo()
        assert not r.separado and r.nome is None and r.args() == []
        proc = _qemu_a_fingir(r)
        try:
            assert r.linhas(proc) is proc.stderr and list(proc.stderr) == _RASTO + ["erro do qemu\n"]
        finally:
            proc.wait(10)
            r.fechar()


# --- texto: UTF-8 também quando a saída vai para outro programa -------------------------------


def _como_um_utilizador() -> dict:
    """O ambiente de quem não mexeu no Python: sem modo UTF-8 nem codificação escolhida."""
    amb = {k: v for k, v in os.environ.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
    amb["PYTHONUTF8"] = "0"
    return amb


def test_mcp_por_stdio_e_utf8_e_cada_mensagem_acaba_em_lf():
    # No Windows o stdin vinha na página de códigos do sistema (um "Á" em UTF-8 deitava o servidor
    # abaixo) e cada resposta acabava em \r\n.
    pedidos = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": servidor_mcp.VERSOES[0], "capabilities": {}}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "inspecionar_placa", "arguments": {"projeto": "/não/existe/Ángela Ω"}}},
    ]
    entrada = "".join(json.dumps(p, ensure_ascii=False) + "\n" for p in pedidos).encode("utf-8")
    r = subprocess.run([sys.executable, "-m", "pcbsim", "mcp"], input=entrada, capture_output=True, env=_como_um_utilizador(), timeout=120)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    assert b"\r" not in r.stdout
    respostas = [json.loads(linha) for linha in r.stdout.decode("utf-8").splitlines()]
    assert [m["id"] for m in respostas] == [1, 2] and respostas[0]["result"]["serverInfo"]["name"] == "pcbsim"
    assert respostas[1]["result"]["isError"] and "Ángela Ω" in respostas[1]["result"]["content"][0]["text"]


def test_saida_para_outro_programa_e_utf8():
    r = subprocess.run([sys.executable, "-m", "pcbsim", "--help"], capture_output=True, env=_como_um_utilizador(), timeout=120)
    assert r.returncode == 0 and "lê um esquemático" in r.stdout.decode("utf-8")


# --- programas instalados e pastas --------------------------------------------------------------


def test_documentos_e_o_espaco_de_trabalho(monkeypatch):
    from pcbsim import espaco

    d = plataforma.documentos()
    assert d.is_absolute()
    if os.name == "nt":
        assert d.is_dir()  # a que o Windows diz (pode estar no OneDrive ou noutro disco)
    else:
        assert d == Path.home() / "Documents"
    monkeypatch.delenv("PCBSIM_ESPACO")
    assert espaco.raiz() == d / "pcbsim-placas"


def test_kicad_7_poe_a_datasheet_fora_dos_campos(tmp_path):
    # Netlist como a do kicad-cli do KiCad 7: (datasheet ...) ao lado dos (fields), não dentro.
    from pcbsim import componentes

    net = tmp_path / "placa.net"
    net.write_text(
        '(export (version "E")\n'
        ' (components\n'
        '  (comp (ref "Q1") (value "BC547A") (footprint "Package_TO_SOT_THT:TO-92_Inline") (datasheet "https://exemplo.pt/bc547.pdf")\n'
        '   (libsource (lib "Transistor_BJT") (part "BC547") (description "NPN")))\n'
        '  (comp (ref "U1") (value "LM358") (datasheet "https://exemplo.pt/de-fora.pdf")\n'
        '   (fields (field (name "Datasheet") "https://exemplo.pt/dos-campos.pdf"))\n'
        '   (libsource (lib "Amplifier_Operational") (part "LM358")))\n'
        '  (comp (ref "R1") (value "10k") (datasheet "~") (libsource (lib "Device") (part "R"))))\n'
        ' (nets))\n', encoding="utf-8")
    nl = kicad.parse_netlist_file(net)
    assert nl.components["Q1"].fields["Datasheet"] == "https://exemplo.pt/bc547.pdf"
    assert nl.components["U1"].fields["Datasheet"] == "https://exemplo.pt/dos-campos.pdf"  # os campos ganham
    assert componentes.dados_de(nl.components["Q1"]).url == "https://exemplo.pt/bc547.pdf"
    assert componentes.dados_de(nl.components["R1"]) is None  # "~" continua a ser nada


if os.name == "nt":

    def _programas(tmp_path, monkeypatch, *ficheiros):
        """Pastas de programas a fingir, com estes ficheiros lá dentro."""
        raizes = {"ProgramW6432": tmp_path / "Program Files", "ProgramFiles": tmp_path / "Program Files",
                  "ProgramFiles(x86)": tmp_path / "Program Files (x86)", "LOCALAPPDATA": tmp_path / "Local"}
        for var, pasta in raizes.items():
            monkeypatch.setenv(var, str(pasta))
        for f in ficheiros:
            (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / f).write_bytes(b"")
        return tmp_path

    def test_no_windows_encontra_o_que_os_instaladores_instalam(tmp_path, monkeypatch):
        t = _programas(tmp_path, monkeypatch, "Program Files/KiCad/9.0/bin/kicad-cli.exe", "Program Files/KiCad/9.0/bin/ngspice.dll",
                       "Local/Programs/KiCad/10.0/bin/kicad-cli.exe", "Program Files/KiCad/8.0/bin/outra.exe",
                       "Program Files/Renode/bin/Renode.exe", "Local/Programs/Arduino IDE/resources/app/lib/backend/resources/arduino-cli.exe")
        assert plataforma.pastas_de_programas() == [t / "Program Files", t / "Program Files (x86)", t / "Local" / "Programs"]
        # a versão mais nova primeiro (10.0 antes de 9.0), esteja instalada para todos ou só para este utilizador
        assert plataforma.procurar("KiCad/*/bin/kicad-cli.exe") == [
            str(t / "Local" / "Programs" / "KiCad" / "10.0" / "bin" / "kicad-cli.exe"), str(t / "Program Files" / "KiCad" / "9.0" / "bin" / "kicad-cli.exe")]
        assert plataforma.procurar("Nada/*.exe") == []
        for var in ("PCBSIM_KICAD_CLI", "PCBSIM_NGSPICE", "PCBSIM_RENODE", "RENODE", "PCBSIM_ARDUINO_CLI"):
            monkeypatch.delenv(var, raising=False)
        monkeypatch.setattr(shutil, "which", lambda nome, *a, **k: None)  # nada no PATH
        from pcbsim import renode, spice

        assert kicad.find_kicad_cli() == str(t / "Local" / "Programs" / "KiCad" / "10.0" / "bin" / "kicad-cli.exe")
        assert t / "Program Files" / "KiCad" / "9.0" / "bin" / "ngspice.dll" in spice.candidatos()
        assert renode.encontrar() == [str(t / "Program Files" / "Renode" / "bin" / "Renode.exe")]
        assert firmware.find_arduino_cli().endswith("arduino-cli.exe")

    def test_no_windows_o_pio_esta_em_scripts(tmp_path, monkeypatch):
        (tmp_path / "Scripts").mkdir()
        (tmp_path / "Scripts" / "pio.exe").write_bytes(b"")
        monkeypatch.delenv("PCBSIM_PIO", raising=False)
        monkeypatch.setattr(sys, "executable", str(tmp_path / "python.exe"))
        assert firmware.find_pio() == str(tmp_path / "Scripts" / "pio.exe")

    def test_no_windows_o_servidor_mcp_arranca_com_o_python_de_consola(tmp_path, monkeypatch):
        for nome in ("python.exe", "pythonw.exe"):
            (tmp_path / nome).write_bytes(b"")
        monkeypatch.setattr(sys, "executable", str(tmp_path / "pythonw.exe"))  # a app com janela
        assert plataforma.python_de_consola() == str(tmp_path / "python.exe")
        assert servidor_mcp.comando() == {"command": str(tmp_path / "python.exe"), "args": ["-m", "pcbsim", "mcp"]}

    def test_no_windows_mostra_o_ficheiro_no_explorador(monkeypatch):
        pedidos = []
        monkeypatch.setattr(subprocess, "run", lambda cmd, **k: pedidos.append(cmd))
        assert plataforma.mostrar_no_gestor("C:/Os meus projetos/placa.pcb_sim") is True
        assert pedidos == ['explorer.exe /select,"C:\\Os meus projetos\\placa.pcb_sim"']

    def test_no_windows_um_caminho_com_acentos_ganha_outro_so_com_ascii(tmp_path, monkeypatch):
        # O QEMU para Windows não abre caminhos com letras fora do ASCII: a pasta de um utilizador
        # chamado José, por exemplo. Vai por outro caminho para o mesmo ficheiro.
        monkeypatch.setenv("PCBSIM_ATALHOS", str(tmp_path / "atalhos"))
        pasta = tmp_path / "José Silva" / "Ωμέγα"
        (pasta / "bin").mkdir(parents=True)
        ficheiro, programa = pasta / "flash image.bin", pasta / "bin" / "qemu-system-xtensa.exe"
        ficheiro.write_bytes(b"abc")
        programa.write_bytes(b"x")
        for modo in ("", "juncao"):  # com os nomes curtos do disco, se os tiver, e só com a junção
            monkeypatch.setenv("PCBSIM_CAMINHOS", modo)
            a = plataforma.caminho_ascii(ficheiro)
            assert a.isascii() and a.endswith("flash image.bin") and os.path.samefile(a, ficheiro)
            Path(a).write_bytes(modo.encode() + b" escrito pelo outro caminho")  # o QEMU também escreve na flash
            assert ficheiro.read_bytes() == modo.encode() + b" escrito pelo outro caminho"
            b = plataforma.caminho_ascii(programa, niveis=2)
            assert b.isascii() and b.endswith(os.path.join("bin", "qemu-system-xtensa.exe")) and os.path.samefile(b, programa)
            assert os.path.samefile(os.path.join(os.path.dirname(b), ".."), pasta)  # o ".." do programa é a mesma pasta
            # A linha de comandos do QEMU só leva caminhos destes.
            r = qemu.QemuRunner(ficheiro, qemu=str(programa))
            try:
                assert all(parte.isascii() for parte in r.command())
                assert r.command()[0].endswith(os.path.join("bin", "qemu-system-xtensa.exe"))
            finally:
                r.stop()
        assert plataforma.caminho_ascii(tmp_path / "sem acentos.bin") == str(tmp_path / "sem acentos.bin")

    def test_no_windows_sem_consola_os_programas_nao_abrem_janelas():
        # Um pcbsim sem consola nenhuma (como a app) lança um programa de linha de comandos, que diz
        # se ficou com uma janela de consola à vista; e outro sem dizer para onde vai a saída dele,
        # que tem de chegar ao mesmo sítio que a do pcbsim.
        neto = "import ctypes; j = ctypes.windll.kernel32.GetConsoleWindow(); print(int(bool(j and ctypes.windll.user32.IsWindowVisible(j))))"
        filho = (
            "import subprocess, sys\n"
            "from pcbsim import plataforma\n"
            "plataforma.sem_janelas_de_consola()\n"
            "plataforma.sem_janelas_de_consola()\n"  # chamar duas vezes não muda nada
            f"r = subprocess.run([sys.executable, '-c', {neto!r}], capture_output=True, text=True)\n"
            "print(r.stdout.strip() or r.stderr, int(getattr(subprocess.Popen, '_pcbsim_sem_janela', False)), flush=True)\n"
            "subprocess.run([sys.executable, '-c', 'print(\"herdada\")'])\n"
        )
        r = subprocess.run([sys.executable, "-c", filho], capture_output=True, text=True, timeout=60,
                           stdin=subprocess.DEVNULL, creationflags=subprocess.DETACHED_PROCESS)
        assert r.stdout.split() == ["0", "1", "herdada"], r.stdout + r.stderr

    def test_no_windows_com_consola_nao_se_mexe_nos_programas():
        # Os testes correm com consola (mesmo escondida): os programas herdam-na e não abrem janelas.
        antes = subprocess.Popen.__init__
        plataforma.sem_janelas_de_consola()
        assert subprocess.Popen.__init__ is antes

    def test_no_windows_a_janela_precisa_do_webview2_e_de_caber_no_ecra():
        assert plataforma.tem_webview2() in (True, False)
        assert plataforma.cabe_no_ecra(1, 1) and not plataforma.cabe_no_ecra(100_000, 100_000)

    def test_no_windows_a_vista_3d_desenhada_pelo_processador_nao_passa_a_frente_da_simulacao(monkeypatch):
        # Dois processos que se põem acima do normal, como o processo do WebView2 que desenha a
        # janela: um ocupa vários núcleos (o processador a desenhar o 3D), o outro quase nada
        # (há placa gráfica). O vigia só mexe no primeiro, e põe a simulação à frente dele:
        # este processo e os simuladores entregues a `vigiar`, antes e depois.
        codigo = (
            "import ctypes, hashlib, sys, threading, time\n"
            "from ctypes import wintypes\n"
            "k32 = ctypes.WinDLL('kernel32')\n"
            "k32.GetCurrentProcess.restype = wintypes.HANDLE\n"
            "k32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]\n"
            "if sys.argv[1] != 'simulador':\n"
            "    k32.SetPriorityClass(k32.GetCurrentProcess(), 0x8000)\n"
            "dados = bytes(4_000_000)\n"
            "def gastar():\n"
            "    while True:\n"
            "        hashlib.sha256(dados).digest()\n"
            "for _ in range(3 if sys.argv[1] == 'gastar' else 0):\n"
            "    threading.Thread(target=gastar, daemon=True).start()\n"
            "print('pronto', flush=True)\n"
            "time.sleep(60)\n"
        )

        def lancar(modo, marca="--type=gpu-process"):
            processo = subprocess.Popen([sys.executable, "-c", codigo, modo, marca], stdout=subprocess.PIPE)
            assert processo.stdout.readline().strip() == b"pronto"
            return processo

        k32, ntdll = plataforma._sistema()
        acima = 0x8000  # ABOVE_NORMAL_PRIORITY_CLASS

        def prioridade(pid):
            processo = k32.OpenProcess(0x1000, False, pid)
            try:
                return k32.GetPriorityClass(processo)
            finally:
                k32.CloseHandle(processo)

        def prioridades(modo):
            return {prioridade(pid) for pid in plataforma._descendentes(k32, os.getpid(), Path(sys.executable).name)
                    if f" {modo} --type=gpu-process" in plataforma._linha_de_comandos(k32, ntdll, pid)}

        monkeypatch.setattr(plataforma, "_SIMULADORES", [])
        monkeypatch.setattr(plataforma, "_CLASSE_DA_SIMULACAO", None)
        # A classe com que este teste corre: a normal num PC; abaixo do normal nas máquinas do GitHub.
        minha = prioridade(os.getpid())
        do_desenho, da_simulacao = plataforma._classes_com_o_processador_a_desenhar(minha)
        processos = [lancar("gastar"), lancar("parado"), lancar("simulador", "qemu")]
        try:
            plataforma.vigiar(processos[2].pid)
            assert acima in prioridades("gastar") and acima in prioridades("parado")
            baixados = plataforma._vigia_do_desenho(nome=Path(sys.executable).name, pausa=0.5, voltas=10)
            assert len(baixados) == 1 and " gastar --type=gpu-process" in plataforma._linha_de_comandos(k32, ntdll, baixados[0])
            assert acima not in prioridades("gastar") and do_desenho in prioridades("gastar")  # o desenho desceu
            assert acima in prioridades("parado")  # quem não gasta o processador fica como estava
            assert prioridade(os.getpid()) == da_simulacao and prioridade(processos[2].pid) == da_simulacao
            processos.append(lancar("simulador", "qemu"))  # um QEMU lançado depois também passa à frente
            plataforma.vigiar(processos[3].pid)
            assert prioridade(processos[3].pid) == da_simulacao
        finally:
            k32.SetPriorityClass(k32.GetCurrentProcess(), minha)
            for processo in processos:
                processo.kill()
                processo.wait(timeout=30)
                processo.stdout.close()

else:

    def test_fora_do_windows_nao_ha_pastas_de_programas_nem_janelas_a_esconder(monkeypatch):
        assert plataforma.pastas_de_programas() == [] and plataforma.procurar("KiCad/*/bin/kicad-cli.exe") == []
        assert plataforma.python_de_consola() == sys.executable
        assert plataforma.tem_webview2() and plataforma.cabe_no_ecra(100_000, 100_000)
        assert plataforma.vigiar_o_desenho() is False  # só o Windows tem o WebView2 a desenhar a janela
        assert plataforma.caminho_ascii("/tmp/José Silva/flash.bin") == "/tmp/José Silva/flash.bin"  # só o Windows precisa
        antes = subprocess.Popen.__init__
        plataforma.sem_janelas_de_consola()
        plataforma.saida_utf8()
        assert subprocess.Popen.__init__ is antes
        pedidos = []
        monkeypatch.setattr(subprocess, "run", lambda cmd, **k: pedidos.append(cmd))
        if sys.platform == "darwin":
            assert plataforma.mostrar_no_gestor("/tmp/placa.pcb_sim") is True and pedidos == [["open", "-R", "/tmp/placa.pcb_sim"]]
        else:
            assert plataforma.mostrar_no_gestor("/tmp/placa.pcb_sim") is False and pedidos == []
