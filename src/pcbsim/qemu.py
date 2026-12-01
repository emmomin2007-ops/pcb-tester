"""Execução do firmware ESP32 no QEMU da Espressif e leitura dos GPIO.

O modelo de GPIO do ESP32 clássico no QEMU da Espressif não guarda o estado
das saídas (no ESP32 clássico os registos OUT/ENABLE não estão ligados). Por
isso, na fase 0, o estado é reconstruído a partir do rasto (trace) de escritas
MMIO que o próprio QEMU emite: cada escrita no bloco `esp32.gpio` passa por
aqui. Funciona com o binário oficial, sem compilar o QEMU. Mais tarde, quando
os periféricos precisarem de injetar entradas (botões, sensores), passamos a
um QEMU com um canal de GPIO próprio.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import socket
import subprocess
import tarfile
import tempfile
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

QEMU_TAG = "esp-develop-9.2.2-20261109"
QEMU_HOME = Path(os.environ.get("PCBSIM_HOME", Path.home() / ".pcbsim")) / "qemu"

# Registos GPIO do ESP32 (offset dentro do bloco esp32.gpio, base 0x3FF44000)
GPIO_OUT, GPIO_OUT_W1TS, GPIO_OUT_W1TC = 0x04, 0x08, 0x0C
GPIO_OUT1, GPIO_OUT1_W1TS, GPIO_OUT1_W1TC = 0x10, 0x14, 0x18
GPIO_ENABLE, GPIO_ENABLE_W1TS, GPIO_ENABLE_W1TC = 0x20, 0x24, 0x28
GPIO_ENABLE1, GPIO_ENABLE1_W1TS, GPIO_ENABLE1_W1TC = 0x2C, 0x30, 0x34

_TRACE_RE = re.compile(
    r"memory_region_ops_write .*?addr (0x[0-9a-f]+) value (0x[0-9a-f]+) size \d+ name '([^']+)'"
)


class QemuError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# Encontrar / instalar o QEMU


def _asset_name() -> str:
    system, machine = platform.system(), platform.machine().lower()
    arch = "aarch64" if machine in ("arm64", "aarch64") else "x86_64"
    if system == "Darwin":
        triple = f"{arch}-apple-darwin"
    elif system == "Linux":
        triple = f"{arch}-linux-gnu"
    else:
        raise QemuError(f"sistema não suportado: {system}")
    version = QEMU_TAG.removeprefix("esp-develop-").replace("-", "_")
    return f"qemu-xtensa-softmmu-esp_develop_{version}-{triple}.tar.xz"


def qemu_url() -> str:
    return f"https://github.com/espressif/qemu/releases/download/{QEMU_TAG}/{_asset_name()}"


def find_qemu() -> str | None:
    env = os.environ.get("PCBSIM_QEMU")
    if env and Path(env).exists():
        return env
    local = QEMU_HOME / "qemu" / "bin" / "qemu-system-xtensa"
    if local.exists():
        return str(local)
    found = shutil.which("qemu-system-xtensa")
    return found


def install_qemu(log=print) -> str:
    """Descarrega o QEMU da Espressif para ~/.pcbsim/qemu."""
    url = qemu_url()
    QEMU_HOME.mkdir(parents=True, exist_ok=True)
    log(f"A descarregar {url}")
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / "qemu.tar.xz"
        urllib.request.urlretrieve(url, archive)
        with tarfile.open(archive, "r:xz") as tf:
            try:
                tf.extractall(QEMU_HOME, filter="data")
            except TypeError:  # Python < 3.12
                tf.extractall(QEMU_HOME)
    exe = QEMU_HOME / "qemu" / "bin" / "qemu-system-xtensa"
    if not exe.exists():
        raise QemuError("o arquivo descarregado não tem qemu-system-xtensa")
    exe.chmod(0o755)
    log(f"QEMU instalado em {exe}")
    return str(exe)


def check_qemu(exe: str) -> str:
    """Devolve a versão, ou levanta erro com uma dica (bibliotecas em falta no macOS)."""
    r = subprocess.run([exe, "--version"], capture_output=True, text=True)
    if r.returncode != 0:
        hint = ""
        if platform.system() == "Darwin":
            hint = "\nNo macOS instala as dependências com: brew install libgcrypt glib pixman sdl2 libslirp"
        raise QemuError(f"o QEMU não arranca: {(r.stderr or r.stdout).strip()}{hint}")
    return r.stdout.splitlines()[0] if r.stdout else "?"


# ---------------------------------------------------------------------------
# Estado dos GPIO


@dataclass
class GpioState:
    out: int = 0  # GPIO 0-31
    out1: int = 0  # GPIO 32-39 (bits 0-7)
    enable: int = 0
    enable1: int = 0

    def level(self, gpio: int) -> int:
        return ((self.out >> gpio) & 1) if gpio < 32 else ((self.out1 >> (gpio - 32)) & 1)

    def is_output(self, gpio: int) -> bool:
        return bool((self.enable >> gpio) & 1) if gpio < 32 else bool((self.enable1 >> (gpio - 32)) & 1)


@dataclass
class GpioTracker:
    """Reconstrói o estado das saídas a partir das escritas nos registos GPIO."""

    state: GpioState = field(default_factory=GpioState)
    on_change: Callable[[GpioState, int, int], None] | None = None  # (estado, gpio, nível)

    def feed_line(self, line: str) -> bool:
        m = _TRACE_RE.search(line)
        if not m or m.group(3) != "esp32.gpio":
            return False
        self.write(int(m.group(1), 16) & 0xFFF, int(m.group(2), 16))
        return True

    def write(self, offset: int, value: int) -> None:
        s = self.state
        before = (s.out, s.out1, s.enable, s.enable1)
        if offset == GPIO_OUT:
            s.out = value
        elif offset == GPIO_OUT_W1TS:
            s.out |= value
        elif offset == GPIO_OUT_W1TC:
            s.out &= ~value & 0xFFFFFFFF
        elif offset == GPIO_OUT1:
            s.out1 = value & 0xFF
        elif offset == GPIO_OUT1_W1TS:
            s.out1 |= value & 0xFF
        elif offset == GPIO_OUT1_W1TC:
            s.out1 &= ~value & 0xFF
        elif offset == GPIO_ENABLE:
            s.enable = value
        elif offset == GPIO_ENABLE_W1TS:
            s.enable |= value
        elif offset == GPIO_ENABLE_W1TC:
            s.enable &= ~value & 0xFFFFFFFF
        elif offset == GPIO_ENABLE1:
            s.enable1 = value & 0xFF
        elif offset == GPIO_ENABLE1_W1TS:
            s.enable1 |= value & 0xFF
        elif offset == GPIO_ENABLE1_W1TC:
            s.enable1 &= ~value & 0xFF
        else:
            return
        after = (s.out, s.out1, s.enable, s.enable1)
        if after != before and self.on_change:
            changed = (before[0] ^ s.out) | (before[2] ^ s.enable)
            changed1 = (before[1] ^ s.out1) | (before[3] ^ s.enable1)
            for g in range(32):
                if changed >> g & 1:
                    self.on_change(s, g, s.level(g))
            for g in range(8):
                if changed1 >> g & 1:
                    self.on_change(s, 32 + g, s.level(32 + g))


# ---------------------------------------------------------------------------
# Processo QEMU


class QemuRunner:
    def __init__(
        self,
        flash_image: str | os.PathLike,
        qemu: str | None = None,
        on_serial: Callable[[str], None] | None = None,
        on_gpio: Callable[[GpioState, int, int], None] | None = None,
    ):
        self.flash_image = Path(flash_image)
        self.qemu = qemu or find_qemu()
        if not self.qemu:
            raise QemuError("QEMU da Espressif não encontrado. Corre `pcbsim instalar-qemu`.")
        self.on_serial = on_serial or (lambda line: None)
        self.tracker = GpioTracker(on_change=on_gpio)
        self.proc: subprocess.Popen | None = None
        self.started_at = 0.0
        self._threads: list[threading.Thread] = []
        self.stderr_tail: list[str] = []
        self._tmp = tempfile.mkdtemp(prefix="pcbsim-", dir="/tmp" if os.path.isdir("/tmp") else None)
        self.serial_socket = os.path.join(self._tmp, "uart0.sock")
        self._sock: socket.socket | None = None

    def command(self) -> list[str]:
        return [
            self.qemu,
            "-machine", "esp32",
            "-display", "none",
            "-monitor", "none",
            # A UART0 vai para um socket: o QEMU espera pela ligação antes de
            # arrancar, por isso não se perde nada da saída inicial.
            "-serial", f"unix:{self.serial_socket},server=on,wait=on",
            "-nic", "none",
            "-drive", f"file={self.flash_image},if=mtd,format=raw",
            "-global", "driver=timer.esp32.timg,property=wdt_disable,value=true",
            "-trace", "memory_region_ops_write",
        ]

    def start(self) -> None:
        self.proc = subprocess.Popen(
            self.command(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            bufsize=1,
            text=True,
            errors="replace",
        )
        self._vigia_proc = self._vigia(self.proc.pid)
        self._sock = self._connect_serial()
        self.started_at = time.monotonic()
        t1 = threading.Thread(target=self._read_serial, daemon=True)
        t2 = threading.Thread(target=self._read_trace, daemon=True)
        self._threads = [t1, t2]
        t1.start()
        t2.start()

    @staticmethod
    def _vigia(pid: int) -> "subprocess.Popen | None":
        """Se o pcbsim morrer sem arrumar (kill, crash), o QEMU não fica órfão."""
        if os.name != "posix":
            return None
        script = f"while kill -0 {os.getpid()} 2>/dev/null; do sleep 1; done; kill {pid} 2>/dev/null; sleep 3; kill -9 {pid} 2>/dev/null"
        try:
            return subprocess.Popen(
                ["/bin/sh", "-c", script],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
            )
        except OSError:
            return None

    def _connect_serial(self, timeout: float = 10.0) -> socket.socket:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.proc and self.proc.poll() is not None:
                err = self.proc.stderr.read() if self.proc.stderr else ""
                raise QemuError(f"o QEMU terminou ao arrancar: {err.strip()[-2000:]}")
            if os.path.exists(self.serial_socket):
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                try:
                    s.connect(self.serial_socket)
                    return s
                except OSError:
                    s.close()
            time.sleep(0.02)
        self.stop()
        raise QemuError("o QEMU não abriu a porta série a tempo")

    def _read_serial(self) -> None:
        assert self._sock
        buf = b""
        while True:
            try:
                chunk = self._sock.recv(4096)
            except OSError:
                break
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                self.on_serial(line.decode("utf-8", "replace").rstrip("\r"))
        if buf:
            self.on_serial(buf.decode("utf-8", "replace").rstrip("\r"))

    def send_serial(self, data: bytes) -> None:
        if self._sock:
            self._sock.sendall(data)

    def _read_trace(self) -> None:
        assert self.proc and self.proc.stderr
        for line in self.proc.stderr:
            if line.startswith("memory_region_ops_write"):
                if line.endswith("'esp32.gpio'\n"):  # filtro rápido antes da regex
                    self.tracker.feed_line(line)
            else:
                self.stderr_tail = (self.stderr_tail + [line.rstrip()])[-20:]

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        vigia = getattr(self, "_vigia_proc", None)
        if vigia is not None and vigia.poll() is None:
            vigia.kill()
            vigia.wait()
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
        shutil.rmtree(self._tmp, ignore_errors=True)

    def elapsed(self) -> float:
        return time.monotonic() - self.started_at if self.started_at else 0.0
