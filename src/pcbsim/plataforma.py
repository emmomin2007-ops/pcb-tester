"""O que muda de um sistema operativo para outro, num só sítio.

- Ligações ao QEMU (`Ponto`): socket unix no macOS e no Linux, como sempre. O Python do
  Windows não tem `socket.AF_UNIX`; lá usa-se TCP em 127.0.0.1.
- Processos (`vigiar`): no Windows, o QEMU morre com o pcbsim (job object), como faz o
  vigia em `sh` no macOS e no Linux.
- Nomes e pastas (`exe`, `pasta_curta`).

O resto do pcbsim não dá pela diferença: os mesmos bytes, pela mesma ordem.
`PCBSIM_LIGACAO=tcp` usa o TCP também no macOS e no Linux (para os testes).
"""

from __future__ import annotations

import os
import socket
import tempfile
import time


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
    """Windows: o processo `pid` passa a morrer com o pcbsim. Devolve False se não deu
    (ou noutro sistema, onde o `QemuRunner` tem o vigia em `sh`); nunca levanta erro."""
    if os.name != "nt":
        return False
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
