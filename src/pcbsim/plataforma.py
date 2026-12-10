"""O que muda de um sistema operativo para outro, num só sítio.

- Ligações ao QEMU (`Ponto`): socket unix no macOS e no Linux, como sempre. O Python do
  Windows não tem `socket.AF_UNIX`; lá usa-se TCP em 127.0.0.1.
- Registo do QEMU (`Registo`): o rasto das escritas chega pelo stderr do QEMU; no Windows
  por um pipe com nome, porque lá o stderr é escrito carácter a carácter.
- Processos (`vigiar`, `sem_janelas_de_consola`): no Windows, o QEMU morre com o pcbsim
  (job object), como faz o vigia em `sh` no macOS e no Linux, e os programas de linha de
  comandos que o pcbsim lança não abrem janelas de consola quando ele corre sem consola.
- Texto (`saida_utf8`): UTF-8 também no Windows, quando a saída vai para outro programa.
- Programas e pastas (`exe`, `pasta_curta`, `procurar`, `documentos`, `mostrar_no_gestor`,
  `caminho_ascii`: o QEMU para Windows não abre caminhos com acentos).
- A janela (`tem_webview2`, `cabe_no_ecra`, `vigiar_o_desenho`): o que o pywebview precisa
  no Windows, e a vista 3D sem passar à frente do QEMU numa máquina sem placa gráfica.

O resto do pcbsim não dá pela diferença: os mesmos bytes, pela mesma ordem.
`PCBSIM_LIGACAO=tcp` usa o TCP também no macOS e no Linux (para os testes).
"""

from __future__ import annotations

import itertools
import os
import re
import socket
import sys
import tempfile
import time
from pathlib import Path


def exe(nome: str) -> str:
    """Nome do ficheiro de um programa: `qemu-system-xtensa.exe` no Windows."""
    return nome + ".exe" if os.name == "nt" else nome


def pasta_curta(prefixo: str) -> str:
    """Pasta temporária com um caminho curto: um socket unix não aceita caminhos longos
    (104 bytes no macOS), e o `tmp_path` do pytest ou o `$TMPDIR` do macOS passam disso."""
    return tempfile.mkdtemp(prefix=prefixo, dir="/tmp" if os.path.isdir("/tmp") else None)


def usa_tcp() -> bool:
    """As ligações ao QEMU vão por TCP? No Windows sempre; noutro sistema só a pedido."""
    if not hasattr(socket, "AF_UNIX"):
        return True
    return os.environ.get("PCBSIM_LIGACAO", "").lower() == "tcp"


class Ponto:
    """Um ponto de ligação entre o pcbsim e o QEMU.

    Socket unix: o QEMU é o servidor e o pcbsim liga-se ao caminho (`<pasta>/<nome>.sock`).
    Com `escuta=True` é ao contrário, para o `-qtest`: o pcbsim escuta e o QEMU liga-se.

    TCP: é sempre o pcbsim que escuta, numa porta livre de 127.0.0.1 escolhida aqui, antes
    de o QEMU arrancar, e é o QEMU que se liga. Assim a porta já está segura quando vai
    para a linha de comandos, e não há tentativas recusadas (no Windows cada uma demora
    segundos). O envio não espera para juntar bytes (`nodelay`), nem do lado do QEMU nem
    deste: sem isso cada passo do relógio do pcbsim ganhava dezenas de milissegundos.
    """

    def __init__(self, pasta: str | os.PathLike, nome: str, escuta: bool = False):
        self.tcp = usa_tcp()
        self.caminho: str | None = None
        self.porta: int | None = None
        self._escuta: socket.socket | None = None
        if self.tcp:
            self._escuta = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self._escuta.bind(("127.0.0.1", 0))
            self._escuta.listen(1)
            self.porta = self._escuta.getsockname()[1]
        else:
            self.caminho = os.path.join(os.fspath(pasta), f"{nome}.sock")
            if escuta:
                self._escuta = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                self._escuta.bind(self.caminho)
                self._escuta.listen(1)

    @classmethod
    def de_caminho(cls, caminho: str | os.PathLike) -> "Ponto":
        """O ponto de um socket unix que o QEMU já criou (ou vai criar) em `caminho`."""
        p = cls.__new__(cls)
        p.tcp, p.caminho, p.porta, p._escuta = False, os.fspath(caminho), None, None
        return p

    def __str__(self) -> str:
        return f"127.0.0.1:{self.porta}" if self.tcp else str(self.caminho)

    def serie(self, esperar: bool = False) -> str:
        """Valor para `-serial`, `-qmp` e `-qtest`. Com `esperar`, o QEMU só arranca depois
        de a ligação estar feita (no TCP é sempre assim: é ele que se liga)."""
        if self.tcp:
            return f"tcp:127.0.0.1:{self.porta},nodelay=on"
        if self._escuta is not None:
            return f"unix:{self.caminho}"
        return f"unix:{self.caminho},server=on,wait={'on' if esperar else 'off'}"

    def chardev(self, ident: str) -> str:
        """Valor para `-chardev` (um socket com o identificador `ident`)."""
        if self.tcp:
            return f"socket,id={ident},host=127.0.0.1,port={self.porta},nodelay=on"
        if self._escuta is not None:
            return f"socket,id={ident},path={self.caminho}"
        return f"socket,id={ident},path={self.caminho},server=on,wait=off"

    def tentar(self, espera: float = 0.02) -> socket.socket | None:
        """Uma tentativa de ligação, de `espera` segundos no máximo. None se o QEMU ainda
        não chegou lá (quem chama vê se o QEMU continua vivo e volta a tentar)."""
        if self._escuta is not None:
            self._escuta.settimeout(espera)
            try:
                s, _ = self._escuta.accept()
            except OSError:  # ainda ninguém se ligou (socket.timeout é um OSError)
                return None
            s.settimeout(None)
            if self.tcp:
                s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            return s
        if os.path.exists(self.caminho):
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                s.connect(self.caminho)
                return s
            except OSError:
                s.close()
        time.sleep(espera)
        return None

    def ligar(self, timeout: float = 10.0) -> socket.socket:
        """O socket ligado ao QEMU; OSError se não houver ligação em `timeout` segundos."""
        fim = time.monotonic() + timeout
        while True:
            s = self.tentar()
            if s is not None:
                return s
            if time.monotonic() > fim:
                raise OSError(f"sem ligação ao QEMU em {self} ao fim de {timeout:g} s")

    def fechar(self) -> None:
        """Deixa de escutar (os sockets já ligados continuam abertos; fecha-os quem os usa)."""
        if self._escuta is not None:
            try:
                self._escuta.close()
            except OSError:
                pass
            self._escuta = None


# ---------------------------------------------------------------------------
# O registo do QEMU: rasto das escritas nos registos e paragens do relógio

_NUMERO = itertools.count(1)


class Registo:
    """Por onde chega ao pcbsim o registo do QEMU (o rasto `memory_region_ops_write` e as
    linhas `pcbsim-passo` do relógio).

    macOS e Linux: o stderr do QEMU, como sempre.

    Windows: o stderr não tem buffer e o QEMU (compilado com o MinGW) escreve nele carácter
    a carácter, com um pedido ao sistema por cada um; com o rasto ligado, o firmware corria
    várias vezes mais devagar do que no macOS e no Linux. Lá pede-se ao QEMU que escreva o
    registo num ficheiro (`-D`), que ele escreve linha a linha, e esse ficheiro é um pipe
    com nome criado aqui antes de o QEMU arrancar. As linhas são as mesmas, pela mesma
    ordem; o stderr fica só com as mensagens de erro do QEMU.
    `PCBSIM_REGISTO=stderr` volta ao stderr (para comparar).
    """

    def __init__(self):
        self.nome: str | None = None  # \\.\pipe\... no Windows
        self._pipe = None  # o lado do pcbsim, até passar para o ficheiro de `linhas`
        if os.name == "nt" and os.environ.get("PCBSIM_REGISTO", "").lower() != "stderr":
            import _winapi

            nome = rf"\\.\pipe\pcbsim-registo-{os.getpid()}-{next(_NUMERO)}-{os.urandom(6).hex()}"
            # Só de entrada, uma só ligação (a do QEMU), em bytes (PIPE_WAIT sozinho), com espaço
            # para o QEMU não ficar à espera de quem lê em cada rajada de escritas.
            self._pipe = _winapi.CreateNamedPipe(
                nome, _winapi.PIPE_ACCESS_INBOUND | _winapi.FILE_FLAG_FIRST_PIPE_INSTANCE, _winapi.PIPE_WAIT,
                1, 0, 1 << 20, 0, _winapi.NULL,
            )
            self.nome = nome

    @property
    def separado(self) -> bool:
        """O registo vem por um canal só dele (e o stderr do QEMU tem de ser lido à parte)?"""
        return self.nome is not None

    def args(self) -> list[str]:
        """O que acrescentar à linha de comandos do QEMU."""
        return ["-D", self.nome] if self.nome else []

    def linhas(self, proc):
        """O ficheiro de texto de onde se leem as linhas do registo; acaba quando o QEMU
        termina. Chama-se uma vez, no fio que as lê."""
        if self._pipe is None:
            return proc.stderr
        import _winapi
        import msvcrt

        pipe, self._pipe = self._pipe, None  # passa a ser do ficheiro, que o fecha
        try:
            _winapi.ConnectNamedPipe(pipe)
        except OSError:
            pass  # o QEMU abre o registo logo ao arrancar: já estava ligado (ou até já fechou)
        return open(msvcrt.open_osfhandle(pipe, os.O_RDONLY), "r", encoding="utf-8", errors="replace")

    def fechar(self) -> None:
        """Fecha o pipe se ninguém o chegou a ler (o ficheiro de `linhas` fecha-o quem o lê)."""
        if self._pipe is not None:
            import _winapi

            pipe, self._pipe = self._pipe, None
            try:
                _winapi.CloseHandle(pipe)
            except OSError:
                pass


# ---------------------------------------------------------------------------
# Processos: o QEMU não fica órfão

_TRABALHO = None  # (kernel32, job object) do Windows, criado na primeira vez


def _trabalho():
    """Job object com "matar ao fechar": quando o pcbsim termina, mesmo morto à força, o
    Windows fecha-lhe o identificador do job e mata os processos que lá estão."""
    global _TRABALHO
    if _TRABALHO is None:
        import ctypes
        from ctypes import wintypes

        class _Contadores(ctypes.Structure):
            _fields_ = [(n, ctypes.c_ulonglong) for n in ("leituras", "escritas", "outras", "lidos", "escritos", "outros")]

        class _Limites(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", wintypes.LARGE_INTEGER),
                ("PerJobUserTimeLimit", wintypes.LARGE_INTEGER),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class _LimitesAlargados(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", _Limites),
                ("IoInfo", _Contadores),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        k32.SetInformationJobObject.restype = wintypes.BOOL
        k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
        k32.AssignProcessToJobObject.restype = wintypes.BOOL
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.CloseHandle.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        job = k32.CreateJobObjectW(None, None)
        if not job:
            raise OSError(ctypes.get_last_error(), "CreateJobObjectW falhou")
        limites = _LimitesAlargados()
        limites.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        # 9 = JobObjectExtendedLimitInformation
        if not k32.SetInformationJobObject(job, 9, ctypes.byref(limites), ctypes.sizeof(limites)):
            raise OSError(ctypes.get_last_error(), "SetInformationJobObject falhou")
        _TRABALHO = (k32, job)
    return _TRABALHO


def vigiar(pid: int) -> bool:
    """Windows: o processo `pid` (o QEMU, o Renode) passa a morrer com o pcbsim. Devolve False
    se não deu (ou noutro sistema, onde o `QemuRunner` tem o vigia em `sh`); nunca levanta
    erro. Se o processador estiver a desenhar a vista 3D (`vigiar_o_desenho`), o processo
    passa também à frente do desenho."""
    if os.name != "nt":
        return False
    _SIMULADORES.append(pid)
    del _SIMULADORES[:-16]  # os das simulações anteriores já acabaram
    if _CLASSE_DA_SIMULACAO is not None:
        _subir(pid, _CLASSE_DA_SIMULACAO)
    try:
        k32, job = _trabalho()
        # PROCESS_SET_QUOTA | PROCESS_TERMINATE: o que o AssignProcessToJobObject pede
        processo = k32.OpenProcess(0x0100 | 0x0001, False, pid)
        if not processo:
            return False
        try:
            return bool(k32.AssignProcessToJobObject(job, processo))
        finally:
            k32.CloseHandle(processo)
    except (OSError, AttributeError):
        return False


def sem_janelas_de_consola() -> None:
    """Windows, quando o pcbsim corre sem consola nenhuma (a app com janela, arrancada com o
    `pythonw.exe`): cada programa de linha de comandos que o pcbsim lança (QEMU, kicad-cli,
    pio, gcc...) abria a sua janela preta. Passam a arrancar com uma consola sem janela, que
    os programas que eles lançarem herdam. Com consola, mesmo escondida (um terminal, outro
    programa que arrancou o pcbsim), e nos outros sistemas, não muda nada."""
    if os.name != "nt":
        return
    import ctypes
    import subprocess

    if ctypes.windll.kernel32.GetConsoleCP() or getattr(subprocess.Popen, "_pcbsim_sem_janela", False):
        return  # há consola (GetConsoleCP só dá 0 sem ela), ou já foi feito
    original = subprocess.Popen.__init__

    def com_descritor(fluxo):
        try:
            fluxo.fileno()
            return fluxo
        except (AttributeError, OSError, ValueError):
            return subprocess.DEVNULL

    def __init__(self, *args, **kwargs):
        pedido = kwargs.get("creationflags", 0)
        if not pedido & (subprocess.CREATE_NEW_CONSOLE | subprocess.DETACHED_PROCESS):
            kwargs["creationflags"] = pedido | subprocess.CREATE_NO_WINDOW
            # Com outra consola, a saída só chega ao sítio da do pcbsim se lhe for dada: quem
            # não disse para onde vai a saída do programa fica com a deste processo (ou nenhuma).
            if len(args) <= 3 and kwargs.get("stdin") is None:
                kwargs["stdin"] = subprocess.DEVNULL
            for posicao, nome, fluxo in ((4, "stdout", sys.__stdout__), (5, "stderr", sys.__stderr__)):
                if len(args) <= posicao and kwargs.get(nome) is None:
                    kwargs[nome] = com_descritor(fluxo)
        original(self, *args, **kwargs)

    subprocess.Popen.__init__ = __init__
    subprocess.Popen._pcbsim_sem_janela = True


# ---------------------------------------------------------------------------
# Texto


def saida_utf8() -> None:
    """Windows: o que o pcbsim escreve para um ficheiro ou para outro programa vai em UTF-8,
    como no macOS e no Linux. Por omissão ia na página de códigos do sistema, que nem tem
    todos os caracteres que o pcbsim escreve (Ω, µ, →): a escrita falhava. Na consola o
    Python já escreve bem; quem escolheu outra codificação (PYTHONIOENCODING) fica com ela."""
    if os.name != "nt" or os.environ.get("PYTHONIOENCODING"):
        return
    for f in (sys.stdout, sys.stderr):
        try:
            if f is not None and not f.isatty() and (f.encoding or "").lower().replace("-", "") != "utf8":
                f.reconfigure(encoding="utf-8")
        except (AttributeError, OSError, ValueError):
            pass  # saída trocada por outro objeto (testes, a app): fica como está


# ---------------------------------------------------------------------------
# Programas instalados e pastas do utilizador


def python_de_consola() -> str:
    """O Python que está a correr, para o arrancar de fora com entrada e saída (o servidor
    MCP). No Windows a app corre sem consola: com o `pythonw.exe` usa-se o `python.exe` que
    está ao lado; com o `PCBSim.exe` da aplicação instalada, o da pasta `python` dela."""
    exe_atual = Path(sys.executable)
    if os.name == "nt":
        ao_lado = exe_atual.with_name("python.exe")
        da_aplicacao = exe_atual.parent / "python" / "python.exe"
        if exe_atual.name.lower() == "pythonw.exe" and ao_lado.exists():
            return str(ao_lado)
        if exe_atual.name.lower() == "pcbsim.exe" and da_aplicacao.exists():
            return str(da_aplicacao)
    return sys.executable


def pastas_de_programas() -> list[Path]:
    """Windows: onde os instaladores põem os programas (para todos os utilizadores e só
    para este). Noutro sistema: nenhuma."""
    if os.name != "nt":
        return []
    pastas: list[Path] = []
    for var in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
        if os.environ.get(var):
            pastas.append(Path(os.environ[var]))
    if os.environ.get("LOCALAPPDATA"):
        pastas.append(Path(os.environ["LOCALAPPDATA"]) / "Programs")
    return list(dict.fromkeys(pastas))


def procurar(*padroes: str) -> list[str]:
    """Windows: o que existe nas pastas de programas com um destes padrões (ex.:
    "KiCad/*/bin/kicad-cli.exe"), por ordem dos padrões e, em cada um, a versão mais nova
    primeiro (10.0 antes de 9.0). Noutro sistema: nada."""
    achados: list[str] = []
    for padrao in padroes:
        deste: list[tuple[list[int], str]] = []
        for raiz in pastas_de_programas():
            try:
                for p in raiz.glob(padrao):
                    deste.append(([int(n) for n in re.findall(r"\d+", p.relative_to(raiz).as_posix())], str(p)))
            except OSError:
                continue
        achados += [c for _, c in sorted(deste, key=lambda par: par[0], reverse=True)]
    return list(dict.fromkeys(achados))


def _nome_curto(caminho: str) -> str | None:
    """O nome curto (8.3) que o Windows dá a um caminho que existe, se o disco os tiver."""
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetShortPathNameW.restype = wintypes.DWORD
    k32.GetShortPathNameW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
    n = k32.GetShortPathNameW(caminho, None, 0)
    if not n:
        return None
    texto = ctypes.create_unicode_buffer(n)
    return texto.value if k32.GetShortPathNameW(caminho, texto, n) else None


def _juncao(pasta: str) -> str | None:
    """Uma junção para `pasta` numa pasta sem acentos (`%ProgramData%\\pcbsim\\atalhos`, ou
    `PCBSIM_ATALHOS`): outro caminho para a mesma pasta, que fica de uma vez para a outra."""
    import _winapi
    import hashlib

    base = os.environ.get("PCBSIM_ATALHOS") or os.path.join(os.environ.get("ProgramData") or "C:\\ProgramData", "pcbsim", "atalhos")
    atalho = os.path.join(base, hashlib.sha1(os.path.normcase(pasta).encode("utf-8")).hexdigest()[:16])
    if not atalho.isascii():
        return None
    try:
        if os.path.isdir(atalho) and os.path.samefile(atalho, pasta):
            return atalho
        os.makedirs(base, exist_ok=True)
        if os.path.lexists(atalho):
            os.rmdir(atalho)  # uma junção antiga, para uma pasta que já não existe (só sai a junção)
        _winapi.CreateJunction(pasta, atalho)
        return atalho if os.path.samefile(atalho, pasta) else None
    except OSError:
        return None


def caminho_ascii(caminho: str | os.PathLike, niveis: int = 1) -> str:
    """Windows: o QEMU abre os ficheiros com as funções antigas do Windows, e um caminho com
    letras fora do ASCII não abre (basta a pasta de um utilizador chamado José). Devolve outro
    caminho, só com ASCII, para o mesmo ficheiro: com o nome curto (8.3) da pasta, se o disco
    os tiver, ou por uma junção numa pasta sem acentos. O fim do caminho fica igual (`niveis`
    partes: o nome do ficheiro; 2 para `bin\\programa.exe`, que procura coisas em `..`).
    Noutro sistema, se já é ASCII ou se não há maneira, devolve o caminho que recebeu."""
    texto = os.fspath(caminho)
    if os.name != "nt" or texto.isascii():
        return texto
    partes = Path(os.path.abspath(texto)).parts
    if len(partes) > niveis:
        pasta, fim = os.path.join(*partes[:-niveis]), os.path.join(*partes[-niveis:])
        if fim.isascii():
            modos = (_juncao,) if os.environ.get("PCBSIM_CAMINHOS", "").lower() == "juncao" else (_nome_curto, _juncao)
            for modo in modos:
                nova = modo(pasta)
                if nova and nova.isascii():
                    return os.path.join(nova, fim)
    curto = _nome_curto(os.path.abspath(texto))
    return curto if curto and curto.isascii() else texto


def documentos() -> Path:
    """A pasta Documentos do utilizador. No Windows pergunta-se ao sistema: pode estar no
    OneDrive ou noutro disco, e então `~/Documents` não é ela."""
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class _Guid(ctypes.Structure):
                _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]

            # FOLDERID_Documents: {FDD39AD0-238F-46AF-ADB4-6C85480369C7}
            pasta = _Guid(0xFDD39AD0, 0x238F, 0x46AF, (ctypes.c_ubyte * 8)(0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7))
            shell32, ole32 = ctypes.WinDLL("shell32"), ctypes.WinDLL("ole32")
            shell32.SHGetKnownFolderPath.restype = ctypes.c_long
            shell32.SHGetKnownFolderPath.argtypes = [ctypes.POINTER(_Guid), wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
            ole32.CoTaskMemFree.restype = None
            ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
            texto = ctypes.c_void_p()
            if shell32.SHGetKnownFolderPath(ctypes.byref(pasta), 0, None, ctypes.byref(texto)) == 0 and texto.value:
                try:
                    caminho = ctypes.wstring_at(texto.value)
                finally:
                    ole32.CoTaskMemFree(texto)
                if caminho:
                    return Path(caminho)
        except (OSError, AttributeError):
            pass
    return Path.home() / "Documents"


def mostrar_no_gestor(caminho: str | os.PathLike) -> bool:
    """Mostra o ficheiro, selecionado, no gestor de ficheiros: o Finder no macOS, o
    Explorador no Windows. False se este sistema não tem essa maneira."""
    import subprocess

    caminho = os.fspath(caminho)
    if sys.platform == "darwin":
        subprocess.run(["open", "-R", caminho], check=False)
        return True
    if os.name == "nt":
        # O Explorador quer as aspas só à volta do caminho (não do argumento todo) e devolve
        # sempre 1; um caminho do Windows não pode ter aspas.
        subprocess.run(f'explorer.exe /select,"{os.path.normpath(caminho)}"', check=False)
        return True
    return False


# ---------------------------------------------------------------------------
# A janela (pywebview)


def tem_webview2() -> bool:
    """Windows: está instalado o WebView2 (o motor do Edge, com que o pywebview mostra a
    janela)? Vem com o Windows 11 e com o Edge. Sem ele o pywebview usaria o motor do
    Internet Explorer, que não mostra as páginas do pcbsim. Noutro sistema: True."""
    if os.name != "nt":
        return True
    import winreg

    cliente = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    for raiz, chave in ((winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\WOW6432Node\\" + cliente),
                        (winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\" + cliente),
                        (winreg.HKEY_CURRENT_USER, "SOFTWARE\\" + cliente)):
        try:
            with winreg.OpenKey(raiz, chave) as k:
                versao = str(winreg.QueryValueEx(k, "pv")[0])
        except OSError:
            continue
        if versao and versao != "0.0.0.0":
            return True
    return False


def cabe_no_ecra(largura: int, altura: int) -> bool:
    """Windows: uma janela deste tamanho cabe na área de trabalho do ecrã principal? O macOS
    encolhe sozinho uma janela maior do que o ecrã; o Windows deixa-a sair para fora, e
    então abre-se maximizada. Noutro sistema: True."""
    if os.name != "nt":
        return True
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        area = wintypes.RECT()
        if not user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(area), 0):  # SPI_GETWORKAREA
            return True
        # O pywebview multiplica o tamanho pedido pela escala do ecrã (125 %, 150 %...).
        dc = user32.GetDC(None)
        escala = (ctypes.windll.gdi32.GetDeviceCaps(dc, 88) or 96) / 96  # LOGPIXELSX
        user32.ReleaseDC(None, dc)
        return largura * escala <= area.right - area.left and altura * escala <= area.bottom - area.top
    except (AttributeError, OSError):
        return True


# ---------------------------------------------------------------------------
# A vista 3D não passa à frente da simulação (Windows sem placa gráfica)

_VIGIA_DO_DESENHO = False  # já há um vigia a correr neste processo
_SIMULADORES: list[int] = []  # os processos entregues a `vigiar` (QEMU, Renode)
_CLASSE_DA_SIMULACAO: int | None = None  # com o processador a desenhar a vista 3D: a classe de prioridade da simulação
# As classes de prioridade do Windows, da mais baixa à mais alta: IDLE, BELOW_NORMAL, NORMAL, ABOVE_NORMAL, HIGH.
_CLASSES = (0x40, 0x4000, 0x20, 0x8000, 0x80)
_SISTEMA = None  # (kernel32, ntdll), preparados na primeira vez


def _desenha_com_o_processador(nucleos: float, processadores: int) -> bool:
    """O processo que desenha a janela ocupa `nucleos` núcleos: é o processador a desenhar o
    3D? Com placa gráfica ocupa uma fração de um núcleo; sem ela, todos os que houver."""
    return nucleos > 0.6 * min(max(processadores, 1), 2)


def _sistema():
    """kernel32 e ntdll com os tipos das funções que o vigia do desenho usa (Windows)."""
    global _SISTEMA
    if _SISTEMA is not None:
        return _SISTEMA
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.Process32FirstW.argtypes = [wintypes.HANDLE, wintypes.LPVOID]
    k32.Process32NextW.argtypes = [wintypes.HANDLE, wintypes.LPVOID]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [wintypes.LPVOID] * 4
    k32.GetPriorityClass.restype = wintypes.DWORD
    k32.GetPriorityClass.argtypes = [wintypes.HANDLE]
    k32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    ntdll.NtQueryInformationProcess.restype = ctypes.c_long
    ntdll.NtQueryInformationProcess.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.ULONG, wintypes.LPVOID]
    _SISTEMA = (k32, ntdll)
    return _SISTEMA


def _subir(pid: int | None, classe: int) -> bool:
    """Sobe um processo (sem `pid`, este) para a classe de prioridade `classe`, se estiver abaixo dela."""
    try:
        k32, _ = _sistema()
        processo = k32.GetCurrentProcess() if pid is None else k32.OpenProcess(0x1000 | 0x0200, False, pid)
        if not processo:
            return False
        try:
            atual = k32.GetPriorityClass(processo)
            if atual not in _CLASSES or _CLASSES.index(atual) >= _CLASSES.index(classe):
                return False
            return bool(k32.SetPriorityClass(processo, classe))
        finally:
            if pid is not None:
                k32.CloseHandle(processo)
    except (OSError, AttributeError, ValueError):
        return False


def _classes_com_o_processador_a_desenhar(minha: int) -> tuple[int, int]:
    """(classe para o processo que desenha, classe para a simulação), a partir da classe com que
    o pcbsim arrancou: o desenho fica com essa (no máximo a normal) e a simulação um degrau acima."""
    i = _CLASSES.index(minha) if minha in _CLASSES else 2
    return _CLASSES[min(i, 2)], _CLASSES[i + 1] if i <= 2 else minha


def _simulacao_a_frente(classe: int) -> None:
    """O pcbsim e os simuladores que lançou (e os que lançar) passam à classe `classe`."""
    global _CLASSE_DA_SIMULACAO
    _CLASSE_DA_SIMULACAO = classe
    _subir(None, classe)
    k32, _ = _sistema()
    meus = set(_descendentes(k32, os.getpid()))  # um pid antigo pode já ser de outro programa
    for pid in list(_SIMULADORES):
        if pid in meus:
            _subir(pid, classe)


def _descendentes(k32, raiz: int, nome: str | None = None) -> list[int]:
    """Os processos lançados pelo processo `raiz` ou pelos que ele lançou (só os com este nome)."""
    import ctypes
    from ctypes import wintypes

    class _Entrada(ctypes.Structure):  # PROCESSENTRY32W
        _fields_ = [
            ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    foto = k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if not foto or foto == wintypes.HANDLE(-1).value:
        return []
    todos = []
    try:
        entrada = _Entrada()
        entrada.dwSize = ctypes.sizeof(_Entrada)
        ha = k32.Process32FirstW(foto, ctypes.byref(entrada))
        while ha:
            todos.append((entrada.th32ProcessID, entrada.th32ParentProcessID, entrada.szExeFile))
            ha = k32.Process32NextW(foto, ctypes.byref(entrada))
    finally:
        k32.CloseHandle(foto)
    familia = {raiz}
    cresceu = True
    while cresceu:
        cresceu = False
        for pid, pai, _ in todos:
            if pai in familia and pid not in familia:
                familia.add(pid)
                cresceu = True
    return [pid for pid, _, exe_ in todos if pid in familia and pid != raiz and (nome is None or exe_.lower() == nome.lower())]


def _linha_de_comandos(k32, ntdll, pid: int) -> str:
    """A linha de comandos de outro processo ("" se o Windows não a der)."""
    import ctypes
    from ctypes import wintypes

    class _Texto(ctypes.Structure):  # UNICODE_STRING
        _fields_ = [("comprimento", ctypes.c_ushort), ("maximo", ctypes.c_ushort), ("texto", ctypes.c_void_p)]

    processo = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not processo:
        return ""
    try:
        preciso = wintypes.ULONG(0)
        ntdll.NtQueryInformationProcess(processo, 60, None, 0, ctypes.byref(preciso))  # 60 = ProcessCommandLineInformation
        if not preciso.value:
            return ""
        dados = ctypes.create_string_buffer(preciso.value)
        if ntdll.NtQueryInformationProcess(processo, 60, dados, preciso.value, ctypes.byref(preciso)) != 0:
            return ""
        texto = _Texto.from_buffer(dados)
        return ctypes.wstring_at(texto.texto, texto.comprimento // 2) if texto.texto else ""
    finally:
        k32.CloseHandle(processo)


def _vigia_do_desenho(nome: str = "msedgewebview2.exe", marca: str = "--type=gpu-process", pausa: float = 2.0,
                      voltas: int | None = None) -> list[int]:
    """Mede o processo que desenha a janela. Quando é o processador que desenha (duas medições
    seguidas), passa-o à prioridade normal e põe a simulação à frente dele. Devolve os
    processos de desenho a que o fez (com `voltas`)."""
    import ctypes
    from ctypes import wintypes

    k32, ntdll = _sistema()
    eu = os.getpid()
    desenha: dict[int, bool] = {}  # pid -> é o processo que desenha?
    medido: dict[int, tuple[float, float]] = {}  # pid -> (instante, segundos de processador gastos)
    seguidas: dict[int, int] = {}
    baixados: list[int] = []
    while voltas is None or voltas > 0:
        voltas = None if voltas is None else voltas - 1
        time.sleep(pausa)
        vivos = _descendentes(k32, eu, nome)
        for pid in [p for p in desenha if p not in vivos]:  # um pid que acabou pode voltar noutro processo
            del desenha[pid]
            medido.pop(pid, None)
            seguidas.pop(pid, None)
        for pid in vivos:
            if pid not in desenha:
                desenha[pid] = marca in _linha_de_comandos(k32, ntdll, pid)
            if not desenha[pid] or pid in baixados:
                continue
            processo = k32.OpenProcess(0x1000 | 0x0200, False, pid)  # ...QUERY_LIMITED_INFORMATION | SET_INFORMATION
            if not processo:
                continue
            try:
                tempos = [wintypes.FILETIME() for _ in range(4)]  # criação, fim, núcleo, utilizador
                if not k32.GetProcessTimes(processo, *[ctypes.byref(t) for t in tempos]):
                    continue
                gasto = sum((t.dwHighDateTime << 32) | t.dwLowDateTime for t in tempos[2:]) / 1e7
                agora, antes = time.monotonic(), medido.get(pid)
                medido[pid] = (agora, gasto)
                if antes is None:
                    continue
                nucleos = (gasto - antes[1]) / max(agora - antes[0], 1e-3)
                seguidas[pid] = seguidas.get(pid, 0) + 1 if _desenha_com_o_processador(nucleos, os.cpu_count() or 1) else 0
                if seguidas[pid] < 2:
                    continue
                para_o_desenho, para_a_simulacao = _classes_com_o_processador_a_desenhar(k32.GetPriorityClass(k32.GetCurrentProcess()))
                atual = k32.GetPriorityClass(processo)
                if atual in _CLASSES and _CLASSES.index(atual) > _CLASSES.index(para_o_desenho):
                    k32.SetPriorityClass(processo, para_o_desenho)
                baixados.append(pid)
                _simulacao_a_frente(para_a_simulacao)
                print(f"Vista 3D: o processo que a desenha ocupa {nucleos:.1f} núcleos do processador (não há placa "
                      "gráfica a desenhar?); a simulação passa à frente dele, para não se atrasar.")
            finally:
                k32.CloseHandle(processo)
    return baixados


def vigiar_o_desenho() -> bool:
    """Windows: o processo do WebView2 que desenha a janela corre à frente dos outros programas
    (prioridade "acima do normal"; é assim no Chromium). Com placa gráfica não se nota. Sem ela
    (máquina virtual, ambiente de trabalho remoto, falta do driver) é o processador que desenha
    a vista 3D, com os núcleos todos, e o QEMU e o pcbsim, de prioridade normal, só correm de
    longe a longe. Como o relógio da simulação anda com o do computador, o firmware demora
    então dez vezes mais a arrancar e o LED pisca aos soluços.

    Um vigia (uma thread) mede esse processo de dois em dois segundos. Quando ocupa mais de um
    núcleo em duas medições seguidas, é o processador a desenhar: troca as prioridades. O
    processo que desenha passa à prioridade com que o pcbsim arrancou (a normal); o pcbsim e
    os simuladores (QEMU, Renode) sobem um degrau (acima do normal). A vista 3D fica com os
    núcleos que a simulação não usa. Com placa gráfica nunca chega a isso e nada muda.
    `PCBSIM_VIGIA_DESENHO=0` desliga-o (testes e comparação). True se o vigia arrancou."""
    global _VIGIA_DO_DESENHO
    if os.name != "nt" or _VIGIA_DO_DESENHO or os.environ.get("PCBSIM_VIGIA_DESENHO") == "0":
        return False
    import threading

    def vigia():
        try:
            _vigia_do_desenho()
        except Exception:  # noqa: BLE001 - o vigia é uma ajuda: sem ele a janela continua a funcionar
            pass

    threading.Thread(target=vigia, daemon=True, name="pcbsim-desenho").start()
    _VIGIA_DO_DESENHO = True
    return True
