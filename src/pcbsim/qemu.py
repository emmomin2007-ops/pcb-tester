"""Execução do firmware ESP32 no QEMU da Espressif e leitura dos GPIO.

O modelo de GPIO do ESP32 clássico no QEMU da Espressif não guarda o estado
das saídas (no ESP32 clássico os registos OUT/ENABLE não estão ligados). Por
isso, na fase 0, o estado é reconstruído a partir do rasto (trace) de escritas
MMIO que o próprio QEMU emite: cada escrita no bloco `esp32.gpio` passa por
aqui. Funciona com o binário oficial, sem compilar o QEMU.

Entradas (botões, sensores digitais): o QEMU oficial não tem maneira de receber o
nível de um pino. O pcbsim aplica um pequeno patch ao QEMU da Espressif
(`qemu_patches/entradas-gpio.patch`, instalado com `pcbsim instalar-qemu
--compilar`) que acrescenta ao bloco esp32.gpio as propriedades `pcbsim-in` e
`pcbsim-mask`; mudam-se em execução pelo QMP (`qom-set`) e o firmware lê-as no
registo GPIO_IN. Com o QEMU oficial, as entradas ficam só na janela.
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

from . import plataforma

QEMU_TAG = "esp-develop-9.2.2-20261109"
QEMU_HOME = Path(os.environ.get("PCBSIM_HOME", Path.home() / ".pcbsim")) / "qemu"
QEMU_PCBSIM_HOME = QEMU_HOME.parent / "qemu-pcbsim"  # QEMU com o patch das entradas
QEMU_EXE = plataforma.exe("qemu-system-xtensa")  # com .exe no Windows

# Pinos com ADC no ESP32 clássico (ADC1 e ADC2)
ADC1_GPIO = (36, 37, 38, 39, 32, 33, 34, 35)
ADC2_GPIO = (4, 0, 2, 15, 13, 12, 14, 27, 25, 26)
# No ESP32-S3: ADC1 no GPIO1-10 e ADC2 no GPIO11-20
ADC_GPIO = {"esp32": (ADC1_GPIO, ADC2_GPIO), "esp32s3": (tuple(range(1, 11)), tuple(range(11, 21)))}


def adc_gpio(familia: str = "esp32") -> tuple[tuple[int, ...], tuple[int, ...]]:
    """(GPIO do ADC1, GPIO do ADC2) da família (num STM32: os do ADC que o Renode lê, e nada)."""
    if familia.startswith("stm32"):
        from . import renode

        return renode.adc_gpio(familia), ()
    return ADC_GPIO.get(familia, ADC_GPIO["esp32"])

# Registos GPIO do ESP32 (offset dentro do bloco esp32.gpio, base 0x3FF44000)
GPIO_OUT, GPIO_OUT_W1TS, GPIO_OUT_W1TC = 0x04, 0x08, 0x0C
GPIO_OUT1, GPIO_OUT1_W1TS, GPIO_OUT1_W1TC = 0x10, 0x14, 0x18
GPIO_ENABLE, GPIO_ENABLE_W1TS, GPIO_ENABLE_W1TC = 0x20, 0x24, 0x28
GPIO_ENABLE1, GPIO_ENABLE1_W1TS, GPIO_ENABLE1_W1TC = 0x2C, 0x30, 0x34

OUT1_MASK = 0x3FFFFF  # GPIO32-53: o ESP32 usa 8 bits, o ESP32-S3 até ao GPIO48

# Matriz de GPIO: GPIO_FUNCn_OUT_SEL_CFG_REG (base, número de GPIOs). Um pino ligado a um
# periférico (OUT_SEL != 256) não segue o GPIO_OUT: o nível é o do periférico.
FUNC_OUT_SEL = {"esp32": (0x530, 40), "esp32s3": (0x554, 49)}
SINAL_GPIO = 256  # SIG_GPIO_OUT_IDX: o pino segue o GPIO_OUT
# Sinais de saída em repouso a 1 (gpio_sig_map.h do ESP-IDF): TX das UART e do TWAI. O QEMU
# passa as tramas/bytes inteiros, por isso o pino fica no nível de repouso.
SINAIS_REPOUSO_1 = {"esp32": {14: "U0TXD", 17: "U1TXD", 198: "U2TXD", 123: "TWAI_TX"},
                    "esp32s3": {12: "U0TXD", 15: "U1TXD", 18: "U2TXD", 116: "TWAI_TX"}}
TWAI_TX = "TWAI_TX"
APB_HZ = 80e6

# Máquina do QEMU e tipo do bloco GPIO para cada família
MAQUINAS = {"esp32": ("esp32", "esp32.gpio", "timer.esp32.timg"), "esp32s3": ("esp32s3", "esp32s3.gpio", "timer.esp.timg")}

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
    elif system == "Windows":
        triple = "x86_64-w64-mingw32"  # o único que a Espressif publica para o Windows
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
    patched = QEMU_PCBSIM_HOME / "bin" / QEMU_EXE
    if patched.exists():
        return str(patched)
    local = QEMU_HOME / "qemu" / "bin" / QEMU_EXE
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
    exe = QEMU_HOME / "qemu" / "bin" / QEMU_EXE
    if not exe.exists():
        raise QemuError("o arquivo descarregado não tem qemu-system-xtensa")
    exe.chmod(0o755)
    log(f"QEMU instalado em {exe}")
    return str(exe)


QEMU_GIT = "https://github.com/espressif/qemu"
RELOGIO = "/machine/pcbsim-relogio"  # relógio do patch (hw/xtensa/pcbsim_relogio.c)

# Marca do patch com que o QEMU foi compilado, ao lado do binário (<prefixo>/share/).
# Serve para avisar quando o repositório tem um patch mais novo do que o QEMU instalado.
MARCA_PATCH = "pcbsim-patch.sha256"


def hash_patch() -> str:
    """SHA-256 do patch do QEMU que vem com esta versão do pcbsim."""
    import hashlib
    from importlib import resources

    return hashlib.sha256(resources.files("pcbsim").joinpath("qemu_patches/entradas-gpio.patch").read_bytes()).hexdigest()


def marca_patch(exe: str | os.PathLike) -> Path:
    """Onde fica a marca do patch para este binário do QEMU."""
    return Path(exe).parent.parent / "share" / MARCA_PATCH


def aviso_patch(exe: str | None) -> str | None:
    """Mensagem a mostrar se o QEMU do pcbsim foi compilado com outro patch; None se está em dia.

    Sem marca: só avisa se é o QEMU em ~/.pcbsim/qemu-pcbsim (compilado antes de haver
    marca). O QEMU oficial e outros binários sem marca não são do pcbsim: ficam calados.
    """
    if not exe:
        return None
    marca = marca_patch(exe)
    try:
        gravado = marca.read_text(encoding="utf-8").strip()
    except OSError:
        gravado = None
    if gravado is None:
        try:
            nosso = Path(exe).resolve() == (QEMU_PCBSIM_HOME / "bin" / QEMU_EXE).resolve()
        except OSError:
            nosso = False
        if not nosso:
            return None
        return ("o QEMU do pcbsim foi compilado antes de haver marca de versão do patch; "
                "pode não ter os modelos mais recentes. Corre `pcbsim instalar-qemu --compilar`.")
    if gravado != hash_patch():
        return ("o QEMU do pcbsim foi compilado com um patch diferente do desta versão do pcbsim; "
                "recompila com `pcbsim instalar-qemu --compilar`.")
    return None


def compile_qemu(log=print, jobs: int | None = None) -> str:
    """Compila o QEMU da Espressif com o patch das entradas para ~/.pcbsim/qemu-pcbsim.

    Precisa de git, ninja, pkg-config e das bibliotecas do QEMU (no macOS:
    brew install ninja pkg-config glib pixman libgcrypt libslirp). Demora uns minutos.
    No Windows compila-se dentro do MSYS2 (`_compile_qemu_windows`).
    """
    from importlib import resources

    if os.name == "nt":
        return _compile_qemu_windows(log, jobs)
    for tool in ("git", "ninja", "pkg-config"):
        if not shutil.which(tool):
            dica = " (brew install ninja pkg-config glib pixman libgcrypt libslirp)" if platform.system() == "Darwin" else ""
            raise QemuError(f"falta o {tool} para compilar o QEMU{dica}")
    src = QEMU_PCBSIM_HOME.parent / "qemu-src"
    patch = resources.files("pcbsim").joinpath("qemu_patches/entradas-gpio.patch").read_bytes()
    if not (src / ".git").exists():
        log(f"A descarregar o código do QEMU da Espressif ({QEMU_TAG})...")
        subprocess.run(["git", "clone", "--depth", "1", "--branch", QEMU_TAG, QEMU_GIT, str(src)], check=True)
    else:
        subprocess.run(["git", "-C", str(src), "checkout", "--", "."], check=True)
        # Ficheiros novos de um patch anterior (o build/ fica, para recompilar mais depressa).
        subprocess.run(["git", "-C", str(src), "clean", "-fdq", "--", "hw", "include"], check=True)
    log("A aplicar o patch do pcbsim (entradas, ADC, I2C, SPI2, CAN, USB, relógio por passos)...")
    subprocess.run(["git", "-C", str(src), "apply", "-"], input=patch, check=True)
    build = src / "build"
    build.mkdir(exist_ok=True)
    opts = [
        "--target-list=xtensa-softmmu", f"--prefix={QEMU_PCBSIM_HOME}", "--enable-gcrypt", "--disable-gnutls", "--enable-slirp",
        "--disable-werror", "--disable-docs", "--disable-gtk", "--disable-sdl", "--disable-vnc", "--disable-capstone",
        "--disable-user", "--disable-tools", "--disable-guest-agent",
    ]
    log("A configurar...")
    subprocess.run(["../configure", *opts], cwd=build, check=True)
    log("A compilar (uns minutos)...")
    subprocess.run(["ninja", f"-j{jobs or os.cpu_count() or 4}"], cwd=build, check=True)
    subprocess.run(["ninja", "install"], cwd=build, check=True)
    exe = QEMU_PCBSIM_HOME / "bin" / QEMU_EXE
    if not exe.exists():
        raise QemuError("a compilação terminou, mas não encontrei o qemu-system-xtensa")
    marca = marca_patch(exe)
    marca.parent.mkdir(parents=True, exist_ok=True)
    marca.write_text(hash_patch() + "\n", encoding="utf-8")
    log(f"QEMU com entradas instalado em {exe}")
    return str(exe)


# O que o QEMU precisa no MSYS2 (a lista da Espressif para o Windows).
MSYS2_PACOTES = (
    "diffutils", "git", "mingw-w64-x86_64-gcc", "mingw-w64-x86_64-glib2", "mingw-w64-x86_64-libgcrypt", "mingw-w64-x86_64-libiconv",
    "mingw-w64-x86_64-ninja", "mingw-w64-x86_64-pixman", "mingw-w64-x86_64-pkg-config", "mingw-w64-x86_64-python", "mingw-w64-x86_64-SDL2",
)


def msys2() -> str | None:
    """O `bash.exe` do MSYS2, onde se compila o QEMU no Windows: `PCBSIM_MSYS2=<pasta do MSYS2>` ou `C:\\msys64`."""
    for pasta in (os.environ.get("PCBSIM_MSYS2"), "C:\\msys64"):
        if pasta and (Path(pasta) / "usr" / "bin" / "bash.exe").exists():
            return str(Path(pasta) / "usr" / "bin" / "bash.exe")
    return None


def _compile_qemu_windows(log=print, jobs: int | None = None) -> str:
    """Windows: a receita da própria Espressif (MSYS2, MINGW64, tudo estático: o
    qemu-system-xtensa.exe não precisa de DLL ao lado), com o patch do pcbsim e sem
    -Werror, como a compilação do macOS e do Linux."""
    from importlib import resources

    bash = msys2()
    if not bash:
        raise QemuError(
            "para compilar o QEMU no Windows é preciso o MSYS2 (https://www.msys2.org, instalado em C:\\msys64, ou "
            "PCBSIM_MSYS2=<pasta do MSYS2>). A aplicação do pcbsim para Windows já traz o QEMU compilado."
        )
    amb = {**os.environ, "MSYSTEM": "MINGW64", "CHERE_INVOKING": "yes", "MSYS": "winsymlinks:native"}

    def correr(guiao: str, pasta: Path) -> None:
        subprocess.run([bash, "-lc", guiao], cwd=pasta, env=amb, check=True, stdin=subprocess.DEVNULL)

    src = QEMU_PCBSIM_HOME.parent / "qemu-src"
    src.parent.mkdir(parents=True, exist_ok=True)
    log("A instalar no MSYS2 o que o QEMU precisa (pacman)...")
    correr("pacman -S --needed --noconfirm " + " ".join(MSYS2_PACOTES), src.parent)
    if not (src / ".git").exists():
        log(f"A descarregar o código do QEMU da Espressif ({QEMU_TAG})...")
        correr(f"git clone -c core.autocrlf=false --depth 1 --branch {QEMU_TAG} {QEMU_GIT} qemu-src", src.parent)
    else:
        correr("git checkout -- . && git clean -fdq -- hw include", src)
    log("A aplicar o patch do pcbsim (entradas, ADC, I2C, SPI2, CAN, USB, relógio por passos)...")
    patch = src.parent / "entradas-gpio.patch"
    patch.write_bytes(resources.files("pcbsim").joinpath("qemu_patches/entradas-gpio.patch").read_bytes())
    correr("git apply ../entradas-gpio.patch", src)
    log("A configurar...")
    correr("sed -i '/--extra-cflags=-Werror/d' .github/workflows/scripts/configure-win.sh && "
           f"TARGET=xtensa-softmmu VERSION=pcbsim-{hash_patch()[:12]} ./.github/workflows/scripts/configure-win.sh", src)
    log("A compilar (uns minutos)...")
    correr(f"ninja -C build -j{jobs or os.cpu_count() or 4} install", src)
    correr("./.github/workflows/scripts/bundle-win-dlls.sh install/qemu/bin", src)
    feito = src / "install" / "qemu"
    if not (feito / "bin" / QEMU_EXE).exists():
        raise QemuError("a compilação terminou, mas não encontrei o qemu-system-xtensa.exe")
    # Só o executável que o pcbsim corre (e as DLL, se as houver) e as ROM dos chips.
    shutil.rmtree(QEMU_PCBSIM_HOME, ignore_errors=True)
    (QEMU_PCBSIM_HOME / "bin").mkdir(parents=True)
    for f in [feito / "bin" / QEMU_EXE, *(feito / "bin").glob("*.dll")]:
        shutil.copy2(f, QEMU_PCBSIM_HOME / "bin" / f.name)
    (QEMU_PCBSIM_HOME / "share" / "qemu").mkdir(parents=True)
    for rom in (feito / "share" / "qemu").glob("esp*.bin"):
        shutil.copy2(rom, QEMU_PCBSIM_HOME / "share" / "qemu" / rom.name)
    exe = QEMU_PCBSIM_HOME / "bin" / QEMU_EXE
    marca_patch(exe).write_text(hash_patch() + "\n", encoding="utf-8")
    log(f"QEMU com entradas instalado em {exe}")
    return str(exe)


_USBJTAG: dict[str, bool] = {}


def tem_usbjtag(exe: str | None) -> bool:
    """Este QEMU tem a porta série do USB-Serial-JTAG do S3 (patch do pcbsim)?"""
    if not exe:
        return False
    if exe not in _USBJTAG:
        try:
            r = subprocess.run([exe, "-machine", "esp32s3", "-device", "pcbsim-usbjtag,help"], capture_output=True, text=True, timeout=10)
            _USBJTAG[exe] = r.returncode == 0 and "chardev" in r.stdout
        except (OSError, subprocess.TimeoutExpired):
            _USBJTAG[exe] = False
    return _USBJTAG[exe]


_RELOGIO: dict[str, bool] = {}


def tem_relogio(exe: str | None) -> bool:
    """Este QEMU tem o relógio do pcbsim (para correr em passos de tempo virtual)?"""
    if not exe:
        return False
    if exe not in _RELOGIO:
        try:
            with open(exe, "rb") as f:
                _RELOGIO[exe] = b"pcbsim-relogio\x00" in f.read()
        except OSError:
            _RELOGIO[exe] = False
    return _RELOGIO[exe]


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
# eFuse do ESP32-S3 com a calibração do ADC


def efuse_s3(caminho: str | os.PathLike) -> Path:
    """Escreve o ficheiro de eFuse do ESP32-S3 para o QEMU (84 palavras, a partir do
    RD_WR_DIS) com a calibração "V1" do ADC: sem ela, o analogReadMilliVolts do
    ESP-IDF 5 recusa-se a calibrar e dá 0. Os valores dão o código de 850 mV que o
    modelo do ADC usa (ver hw/gpio/esp32_gpio.c no patch)."""
    palavras = [0] * 84

    def pôr(bloco: int, bit: int, n: int, valor: int) -> None:
        base = {0: 0, 1: 6}.get(bloco, 12 + (bloco - 2) * 8)
        for i in range(n):
            if valor >> i & 1:
                b = bit + i
                palavras[base + b // 32] |= 1 << (b % 32)

    pôr(2, 128, 2, 1)  # BLK_VERSION_MAJOR = 1: "ADC calib V1"
    # ADC1_CAL_VOL_ATTEN0..3 e ADC2_CAL_VOL_ATTEN0..3 (diferenças da esp_efuse_rtc_calib.c)
    for bit, n, v in ((201, 8, 79), (209, 8, 96), (217, 8, 66), (225, 8, 223), (233, 8, 40), (241, 7, 10), (248, 7, 20)):
        pôr(2, bit, n, v)
    pôr(1, 186, 6, 15)  # ADC2_CAL_VOL_ATTEN3 está no BLOCK1
    p = Path(caminho)
    p.write_bytes(b"".join(w.to_bytes(4, "little") for w in palavras))
    return p


# ---------------------------------------------------------------------------
# Estado dos GPIO


@dataclass
class GpioState:
    out: int = 0  # GPIO 0-31
    out1: int = 0  # GPIO 32-39 no ESP32 (bits 0-7), 32-48 no ESP32-S3 (bits 0-16)
    enable: int = 0
    enable1: int = 0
    familia: str = "esp32"
    sinal: dict = field(default_factory=dict)  # GPIO -> sinal do periférico na matriz (sem os de GPIO simples)

    def periferico(self, gpio: int) -> str | None:
        """Nome do sinal de periférico no pino (ex.: "TWAI_TX"), se é um dos conhecidos."""
        s = self.sinal.get(gpio)
        return SINAIS_REPOUSO_1.get(self.familia, {}).get(s) if s is not None else None

    def level(self, gpio: int) -> int:
        if self.periferico(gpio):
            return 1  # TX da UART/TWAI em repouso (os bits não estão no rasto)
        return ((self.out >> gpio) & 1) if gpio < 32 else ((self.out1 >> (gpio - 32)) & 1)

    def is_output(self, gpio: int) -> bool:
        return bool((self.enable >> gpio) & 1) if gpio < 32 else bool((self.enable1 >> (gpio - 32)) & 1)


@dataclass
class GpioTracker:
    """Reconstrói o estado das saídas a partir das escritas nos registos GPIO."""

    state: GpioState = field(default_factory=GpioState)
    on_change: Callable[[GpioState, int, int], None] | None = None  # (estado, gpio, nível)
    btr: list = field(default_factory=lambda: [None, None])  # BUS_TIMING_0/1 do TWAI

    def feed_twai(self, line: str) -> bool:
        """Escritas nos registos do TWAI: só interessam os do bitrate."""
        m = _TRACE_RE.search(line)
        if not m:
            return False
        off = int(m.group(1), 16) & 0xFF
        if off in (0x18, 0x1C):
            self.btr[(off - 0x18) // 4] = int(m.group(2), 16)
            return True
        return False

    def bitrate_can(self) -> float | None:
        """bit/s pelos registos do TWAI (modo SJA1000): tq = 2·(BRP+1)/APB, bit = (3 + TSEG1 + TSEG2)·tq."""
        b0, b1 = self.btr
        if b0 is None or b1 is None:
            return None
        brp = b0 & (0x3FFF if self.state.familia == "esp32s3" else 0x3F)
        tseg1, tseg2 = b1 & 0xF, (b1 >> 4) & 0x7
        return APB_HZ / (2 * (brp + 1) * (3 + tseg1 + tseg2))

    def feed_line(self, line: str) -> bool:
        m = _TRACE_RE.search(line)
        if not m or m.group(3) != "esp32.gpio":
            return False
        self.write(int(m.group(1), 16) & 0xFFF, int(m.group(2), 16))
        return True

    def write(self, offset: int, value: int) -> None:
        s = self.state
        base, n = FUNC_OUT_SEL.get(s.familia, FUNC_OUT_SEL["esp32"])
        if base <= offset < base + 4 * n and offset % 4 == 0:
            g = (offset - base) // 4
            antes = s.level(g)
            sel = value & 0x1FF
            if sel == SINAL_GPIO:
                s.sinal.pop(g, None)
            else:
                s.sinal[g] = sel
            if s.level(g) != antes and self.on_change and s.is_output(g):
                self.on_change(s, g, s.level(g))
            return
        before = (s.out, s.out1, s.enable, s.enable1)
        if offset == GPIO_OUT:
            s.out = value
        elif offset == GPIO_OUT_W1TS:
            s.out |= value
        elif offset == GPIO_OUT_W1TC:
            s.out &= ~value & 0xFFFFFFFF
        elif offset == GPIO_OUT1:
            s.out1 = value & OUT1_MASK
        elif offset == GPIO_OUT1_W1TS:
            s.out1 |= value & OUT1_MASK
        elif offset == GPIO_OUT1_W1TC:
            s.out1 &= ~value & OUT1_MASK
        elif offset == GPIO_ENABLE:
            s.enable = value
        elif offset == GPIO_ENABLE_W1TS:
            s.enable |= value
        elif offset == GPIO_ENABLE_W1TC:
            s.enable &= ~value & 0xFFFFFFFF
        elif offset == GPIO_ENABLE1:
            s.enable1 = value & OUT1_MASK
        elif offset == GPIO_ENABLE1_W1TS:
            s.enable1 |= value & OUT1_MASK
        elif offset == GPIO_ENABLE1_W1TC:
            s.enable1 &= ~value & OUT1_MASK
        else:
            return
        after = (s.out, s.out1, s.enable, s.enable1)
        if after != before and self.on_change:
            changed = (before[0] ^ s.out) | (before[2] ^ s.enable)
            changed1 = (before[1] ^ s.out1) | (before[3] ^ s.enable1)
            for g in range(32):
                if changed >> g & 1:
                    self.on_change(s, g, s.level(g))
            for g in range(22):
                if changed1 >> g & 1:
                    self.on_change(s, 32 + g, s.level(32 + g))


# ---------------------------------------------------------------------------
# Processo QEMU


class Qmp:
    """Cliente mínimo do QMP (JSON por um socket: unix, ou TCP no Windows).

    Os eventos que chegam pelo meio (STOP, RESUME, RESET...) ficam numa fila, para
    o modo por passos poder esperar pelo STOP de cada paragem do relógio.
    """

    def __init__(self, path: "str | plataforma.Ponto", timeout: float = 10.0):
        import json

        self._json = json
        self._timeout = timeout
        ponto = path if isinstance(path, plataforma.Ponto) else plataforma.Ponto.de_caminho(path)
        self._s = ponto.ligar(timeout)
        self._buf = b""
        self._lock = threading.Lock()
        self.eventos: list[str] = []
        self._read()  # saudação
        self.cmd("qmp_capabilities")

    def _linha(self, timeout: float | None = None) -> bytes | None:
        """Uma linha do socket; None se não chegar nada em `timeout` segundos."""
        import select

        fim = time.monotonic() + (self._timeout if timeout is None else timeout)
        while b"\n" not in self._buf:
            resto = fim - time.monotonic()
            if resto <= 0 or not select.select([self._s], [], [], resto)[0]:
                if timeout is None:
                    raise QemuError("o QMP não respondeu a tempo")
                return None
            chunk = self._s.recv(65536)
            if not chunk:
                raise QemuError("o QMP fechou a ligação")
            self._buf += chunk
        linha, self._buf = self._buf.split(b"\n", 1)
        return linha

    def _read(self) -> dict:
        while True:
            msg = self._json.loads(self._linha())
            if "event" in msg:
                self.eventos = (self.eventos + [msg["event"]])[-100:]
                continue
            return msg

    def cmd(self, execute: str, **args):
        with self._lock:
            self._s.sendall(self._json.dumps({"execute": execute, "arguments": args} if args else {"execute": execute}).encode() + b"\n")
            r = self._read()
        if "error" in r:
            raise QemuError(f"{execute}: {r['error'].get('desc', r['error'])}")
        return r.get("return")

    def esquecer_evento(self, nome: str) -> None:
        with self._lock:
            self.eventos = [e for e in self.eventos if e != nome]

    def esperar_evento(self, nome: str, timeout: float = 10.0) -> bool:
        """Espera pelo evento `nome` (e tira-o da fila). False se não chegar a tempo."""
        fim = time.monotonic() + timeout
        with self._lock:
            while nome not in self.eventos:
                resto = fim - time.monotonic()
                linha = self._linha(resto) if resto > 0 else None
                if linha is None:
                    return False
                msg = self._json.loads(linha)
                if "event" in msg:
                    self.eventos = (self.eventos + [msg["event"]])[-100:]
            self.eventos.remove(nome)
            return True

    def find_type(self, tipo: str, raiz: str = "/machine", fundo: int = 4) -> str | None:
        for item in self.cmd("qom-list", path=raiz) or []:
            t = item.get("type", "")
            if t == f"child<{tipo}>":
                return f"{raiz}/{item['name']}"
        if fundo:
            for item in self.cmd("qom-list", path=raiz) or []:
                if item.get("type", "").startswith("child<"):
                    r = self.find_type(tipo, f"{raiz}/{item['name']}", fundo - 1)
                    if r:
                        return r
        return None

    def has_property(self, path: str, nome: str) -> bool:
        return any(i.get("name") == nome for i in self.cmd("qom-list", path=path) or [])

    def close(self) -> None:
        try:
            self._s.close()
        except OSError:
            pass


class QemuRunner:
    def __init__(
        self,
        flash_image: str | os.PathLike,
        qemu: str | None = None,
        on_serial: Callable[[str], None] | None = None,
        on_gpio: Callable[[GpioState, int, int], None] | None = None,
        familia: str = "esp32",
    ):
        if familia not in MAQUINAS:
            raise QemuError(f"o pcbsim ainda não simula a família {familia}")
        self.familia = familia
        self.flash_image = Path(flash_image)
        self.qemu = qemu or find_qemu()
        if not self.qemu:
            raise QemuError("QEMU da Espressif não encontrado. Corre `pcbsim instalar-qemu`.")
        self.on_serial = on_serial or (lambda line: None)
        self.tracker = GpioTracker(state=GpioState(familia=familia), on_change=on_gpio)
        self.proc: subprocess.Popen | None = None
        self.started_at = 0.0
        self._threads: list[threading.Thread] = []
        self.stderr_tail: list[str] = []
        self._tmp = plataforma.pasta_curta("pcbsim-")
        # Pontos de ligação ao QEMU: sockets unix nesta pasta ou, no Windows, portas TCP locais.
        self.serial_socket = plataforma.Ponto(self._tmp, "uart0")
        # ESP32-S3: o Serial com "USB CDC On Boot" sai pelo USB-Serial-JTAG (patch do pcbsim)
        self.usb = familia == "esp32s3" and tem_usbjtag(self.qemu)
        self.usb_socket = plataforma.Ponto(self._tmp, "usb")
        self._usb_sock: socket.socket | None = None
        self._sock: socket.socket | None = None
        self.qmp_socket = plataforma.Ponto(self._tmp, "qmp")
        self._qmp: Qmp | None = None
        # Por onde vem o rasto das escritas: o stderr do QEMU ou, no Windows, um pipe com nome.
        self._registo = plataforma.Registo()
        self._gpio_path: str | None = None
        self.entradas = False  # True se este QEMU recebe entradas (patch do pcbsim)
        self.adc = False  # True se este QEMU tem o ADC do pcbsim (analogRead)
        self.niveis_iniciais: dict[int, int] = {}  # GPIO -> nível, aplicado antes de o firmware arrancar
        self.adc_inicial: dict[int, float] = {}  # GPIO -> tensão (V)
        self.i2c = False  # True se este QEMU tem o ecrã e o sensor I2C do pcbsim
        self.i2c_inicial: dict[str, dict] = {}  # "ecra"/"sensor" -> {ativo, endereco, temperatura_c, humidade}
        # ESP32-S3: ADC isolado no GP-SPI2 e nó CAN do pcbsim (patch do QEMU)
        self.amc = False
        self.amc_inicial: dict = {}  # {"ativo", "drdy", "ain_uv": [ch0, ch1, ch2]}
        self.can = False
        self.can_inicial: dict = {}  # {"ativo", "periodicos": ["100#01@50", ...]}
        # Modo por passos (relógio do pcbsim no QEMU): o QEMU para sozinho no fim de cada
        # passo de tempo virtual e a simulação corre aí os modelos de fora do chip.
        self.passo_s: float | None = None  # pedido antes de start(); None = tempo real
        self.icount = False  # -icount: o mesmo resultado em todas as corridas (mais lento)
        self.passos = False  # ficou ativo (o QEMU tem o relógio do pcbsim)
        self.t_virtual = 0.0  # tempo virtual da última paragem (s)
        self.paragens = 0  # paragens já vistas no registo do QEMU
        self.perfil = {"cont": 0.0, "ate_stop": 0.0, "rasto": 0.0, "passos": 0}  # s acumulados por parte do passo
        self._cond_passo = threading.Condition()
        self.em_reset = False  # EN a 0 ou brownout: o chip está parado
        self.escritas_mmio = 0  # escritas do firmware em registos (todas), vistas no rasto

    @staticmethod
    def _ficheiro(caminho) -> str:
        """Um ficheiro para uma opção do QEMU: no Windows por um caminho só com ASCII (o QEMU
        não abre outros), e com as vírgulas a dobrar (a vírgula separa as partes da opção)."""
        return plataforma.caminho_ascii(caminho).replace(",", ",,")

    def command(self) -> list[str]:
        return [
            # Windows: também o QEMU arranca por um caminho só com ASCII (procura as ROM ao lado dele).
            plataforma.caminho_ascii(self.qemu, niveis=2),
            "-machine", MAQUINAS[self.familia][0],
            "-display", "none",
            "-monitor", "none",
            # A UART0 vai para um socket: o QEMU espera pela ligação antes de
            # arrancar, por isso não se perde nada da saída inicial.
            "-serial", self.serial_socket.serie(esperar=True),
            *(["-chardev", self.usb_socket.chardev("pcbsim-usb")] if self.usb else []),
            "-nic", "none",
            "-drive", f"file={self._ficheiro(self.flash_image)},if=mtd,format=raw",
            *self._efuse_args(),
            "-global", f"driver={MAQUINAS[self.familia][2]},property=wdt_disable,value=true",
            "-trace", "memory_region_ops_write",
            *self._registo.args(),
            # Com -icount o relógio virtual anda com as instruções: duas corridas iguais dão o
            # mesmo resultado (shift=2: 4 ns por instrução, ~240 MHz; sleep=off: sem esperas).
            *(["-icount", "shift=2,sleep=off"] if self.icount and tem_relogio(self.qemu) else []),
            # Começa parado: liga-se o QMP, põem-se os níveis das entradas e só então arranca.
            "-S",
            "-qmp", self.qmp_socket.serie(),
        ]

    def _efuse_args(self) -> list[str]:
        if self.familia != "esp32s3":
            return []
        f = efuse_s3(os.path.join(self._tmp, "efuse.bin"))
        return ["-drive", f"file={self._ficheiro(f)},if=none,format=raw,id=efuse", "-global", "driver=nvram.esp32s3.efuse,property=drive,value=efuse"]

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
        try:
            self._sock = self._connect_serial()
            if self.usb:
                self._usb_sock = self._connect_serial(ponto=self.usb_socket)
        except BaseException:
            self.stop()  # nunca deixar o QEMU a correr sozinho
            raise
        try:
            self._qmp = Qmp(self.qmp_socket)
            self._gpio_path = self._qmp.find_type(MAQUINAS[self.familia][1])
            self.entradas = bool(self._gpio_path) and self._qmp.has_property(self._gpio_path, "pcbsim-in")
            if self.entradas and self.familia == "esp32s3":
                self.entradas = self._s3_le_entradas()
            # O ADC (bloco SENS): no S3 só com o QEMU que já tem a região "sens-s3".
            self.adc = bool(self._gpio_path) and self._qmp.has_property(self._gpio_path, "pcbsim-adc")
            if self.adc and self.familia == "esp32s3":
                self.adc = self._qmp.has_property(self._gpio_path, "esp32.gpio.sens-s3[0]")
            if self.entradas and self.niveis_iniciais:
                self.set_inputs(self.niveis_iniciais)
            if self.adc and self.adc_inicial:
                self.set_adc(self.adc_inicial)
            self._i2c_paths = {}
            for tipo, nome in (("ecra", "pcbsim-ecra"), ("sensor", "pcbsim-sensor")):
                caminho = f"{self._gpio_path.rsplit('/', 1)[0]}/{nome}" if self._gpio_path else ""
                # Com o QEMU oficial o caminho não existe (e o `qom-list` de um caminho que não existe é um erro).
                if caminho and self._qom_existe(caminho) and self._qmp.has_property(caminho, "pcbsim-ativo"):
                    self._i2c_paths[tipo] = caminho
            self.i2c = len(self._i2c_paths) == 2
            for tipo, cfg in self.i2c_inicial.items():
                self.set_i2c(tipo, **cfg)
            if self.familia == "esp32s3":
                self.amc = self._qmp.has_property("/machine/soc/pcbsim-amc", "pcbsim-ativo") if self._qom_existe("/machine/soc/pcbsim-amc") else False
                self.can = self._qmp.has_property("/machine/soc/pcbsim-can", "pcbsim-ativo") if self._qom_existe("/machine/soc/pcbsim-can") else False
                if self.amc and self.amc_inicial:
                    self.set_amc(**self.amc_inicial)
                if self.can and self.can_inicial:
                    self.set_can(**self.can_inicial)
            self.passos = bool(self.passo_s) and self._qom_existe(RELOGIO)
            if self.passos:
                # Fica parado: quem corre o firmware é avancar(), um passo de cada vez.
                self._qmp.cmd("qom-set", path=RELOGIO, property="passo-ns", value=max(1000, round(self.passo_s * 1e9)))
            else:
                self._qmp.cmd("cont")
        except (OSError, QemuError) as e:
            self.stop()
            raise QemuError(f"não consegui falar com o QEMU (QMP): {e}") from e
        self.started_at = time.monotonic()
        t1 = threading.Thread(target=self._read_serial, daemon=True)
        t2 = threading.Thread(target=self._read_trace, daemon=True)
        self._threads = [t1, t2]
        if self._usb_sock is not None:
            self._threads.append(threading.Thread(target=self._read_serial, args=(self._usb_sock,), daemon=True))
        if self._registo.separado:  # Windows: o stderr só traz as mensagens de erro do QEMU, lidas à parte
            self._threads.append(threading.Thread(target=self._read_trace, args=(self.proc.stderr,), daemon=True))
        for t in self._threads:
            t.start()

    def _s3_le_entradas(self) -> bool:
        """O bloco GPIO do S3 herda as propriedades do pcbsim, mas o GPIO_IN só as lê com
        o patch do S3 (QEMU compilado depois desta versão). Experimenta com o chip parado."""
        assert self._qmp is not None
        try:
            for prop, val in (("pcbsim-in", 1 << 4), ("pcbsim-mask", 1 << 4)):
                self._qmp.cmd("qom-set", path=self._gpio_path, property=prop, value=val)
            txt = self._qmp.cmd("human-monitor-command", **{"command-line": "xp /1wx 0x6000403c"})
            ok = int(txt.split()[-1], 16) & (1 << 4) != 0
        except (QemuError, ValueError, IndexError):
            ok = False
        for prop in ("pcbsim-in", "pcbsim-mask"):
            self._qmp.cmd("qom-set", path=self._gpio_path, property=prop, value=0)
        return ok

    @staticmethod
    def _vigia(pid: int) -> "subprocess.Popen | None":
        """Se o pcbsim morrer sem arrumar (kill, crash), o QEMU não fica órfão."""
        if os.name != "posix":
            plataforma.vigiar(pid)  # Windows: um job object faz o mesmo
            return None
        script = f"while kill -0 {os.getpid()} 2>/dev/null; do sleep 1; done; kill {pid} 2>/dev/null; sleep 3; kill -9 {pid} 2>/dev/null"
        try:
            return subprocess.Popen(
                ["/bin/sh", "-c", script],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
            )
        except OSError:
            return None

    def set_inputs(self, niveis: dict[int, int]) -> bool:
        """Nível imposto de fora em cada GPIO de entrada (os outros seguem o pull-up)."""
        if not self.entradas or self._qmp is None:
            return False
        v = m = v1 = m1 = 0
        for g, n in niveis.items():
            if 0 <= g < 32:
                m |= 1 << g
                v |= (1 << g) if n else 0
            elif 32 <= g < 54:
                m1 |= 1 << (g - 32)
                v1 |= (1 << (g - 32)) if n else 0
        for prop, val in (("pcbsim-in", v), ("pcbsim-mask", m), ("pcbsim-in1", v1), ("pcbsim-mask1", m1)):
            self._qmp.cmd("qom-set", path=self._gpio_path, property=prop, value=val)
        return True

    def set_adc(self, tensoes: dict[int, float]) -> bool:
        """Tensão (V) em cada pino com ADC; o firmware lê-a com analogRead."""
        if not self.adc or self._qmp is None:
            return False
        txt = ",".join(f"{g}={max(0, round(v * 1000))}" for g, v in sorted(tensoes.items()) if 0 <= g < 40)  # ESP_GPIO_MAX_PINS
        self._qmp.cmd("qom-set", path=self._gpio_path, property="pcbsim-adc", value=txt)
        return True

    def set_i2c(self, tipo: str, ativo: bool | None = None, endereco: int | None = None,
                temperatura_c: float | None = None, humidade: float | None = None) -> bool:
        """Ecrã ("ecra") ou sensor ("sensor") no I2C0: presente, endereço e valores medidos."""
        caminho = getattr(self, "_i2c_paths", {}).get(tipo)
        if not self.i2c or self._qmp is None or not caminho:
            return False
        if endereco is not None:
            self._qmp.cmd("qom-set", path=caminho, property="pcbsim-endereco", value=int(endereco))
        if ativo is not None:
            self._qmp.cmd("qom-set", path=caminho, property="pcbsim-ativo", value=bool(ativo))
        if temperatura_c is not None:
            self._qmp.cmd("qom-set", path=caminho, property="pcbsim-temperatura", value=round(temperatura_c * 1000))
        if humidade is not None:
            self._qmp.cmd("qom-set", path=caminho, property="pcbsim-humidade", value=round(humidade * 1000))
        return True

    def _qom_existe(self, caminho: str) -> bool:
        pai, nome = caminho.rsplit("/", 1)
        try:
            return any(i.get("name") == nome for i in self._qmp.cmd("qom-list", path=pai) or [])
        except QemuError:
            return False

    def set_amc(self, ativo: bool | None = None, drdy: int | None = None, ain_uv: list | None = None) -> bool:
        """ADC isolado (AMC131M03) no GP-SPI2 do S3: ligado, GPIO do /DRDY e tensão em cada entrada (µV)."""
        if not self.amc or self._qmp is None:
            return False
        caminho = "/machine/soc/pcbsim-amc"
        if drdy is not None:
            self._qmp.cmd("qom-set", path=caminho, property="pcbsim-drdy", value=int(drdy))
        for ch, uv in enumerate(ain_uv or []):
            if uv is not None:
                self._qmp.cmd("qom-set", path=caminho, property=f"pcbsim-ain{ch}-uv", value=int(max(-2**31, min(2**31 - 1, round(uv)))))
        if ativo is not None:
            self._qmp.cmd("qom-set", path=caminho, property="pcbsim-ativo", value=bool(ativo))
        return True

    def set_can(self, ativo: bool | None = None, periodicos: list[str] | None = None) -> bool:
        """Nó CAN do pcbsim: ligado ao barramento e mensagens periódicas ("100#01@50")."""
        if not self.can or self._qmp is None:
            return False
        caminho = "/machine/soc/pcbsim-can"
        if periodicos is not None:
            self._qmp.cmd("qom-set", path=caminho, property="pcbsim-periodicos", value=";".join(periodicos))
        if ativo is not None:
            self._qmp.cmd("qom-set", path=caminho, property="pcbsim-ativo", value=bool(ativo))
        return True

    def can_enviar(self, frame: str) -> bool:
        if not self.can or self._qmp is None:
            return False
        self._qmp.cmd("qom-set", path="/machine/soc/pcbsim-can", property="pcbsim-enviar", value=frame)
        return True

    def can_recebidas(self) -> list[tuple[int, str, str]]:
        """Mensagens que o firmware enviou desde a última leitura: (t_ms, id, dados em hex)."""
        if not self.can or self._qmp is None:
            return []
        txt = self._qmp.cmd("qom-get", path="/machine/soc/pcbsim-can", property="pcbsim-recebidas") or ""
        out = []
        for item in txt.split(";"):
            if ":" in item and "#" in item:
                t, resto = item.split(":", 1)
                ident, dados = resto.split("#", 1)
                out.append((int(t), ident, dados))
        return out

    def ler_ecra(self, versao_vista: int = -1) -> tuple[dict, bytes | None] | None:
        """Estado do ecrã e a imagem (1024 bytes), só se mudou desde `versao_vista`."""
        caminho = getattr(self, "_i2c_paths", {}).get("ecra")
        if not self.i2c or self._qmp is None or not caminho:
            return None
        txt = self._qmp.cmd("qom-get", path=caminho, property="pcbsim-estado")
        estado = {k: int(v) for k, v in (x.split("=") for x in txt.split(","))}
        if estado["versao"] == versao_vista:
            return estado, None
        img = bytes.fromhex(self._qmp.cmd("qom-get", path=caminho, property="pcbsim-imagem"))
        return estado, img

    def reset(self) -> None:
        """Botão de reset (EN): reinicia o chip, como na placa."""
        if self._qmp is not None:
            self.em_reset = False
            self._qmp.cmd("system_reset")
            if not self.passos:  # no modo por passos é o próximo avancar() que o põe a correr
                self._qmp.cmd("cont")

    def hold_reset(self) -> None:
        """EN a 0: o chip para e os pinos ficam soltos (saídas desligadas) até se largar."""
        if self._qmp is None:
            return
        self.em_reset = True
        if not self.passos:  # no modo por passos o QEMU já está parado, no fim de um passo
            self._qmp.cmd("stop")
            time.sleep(0.1)  # deixar chegar o rasto das escritas feitas antes de parar
        self.tracker.write(GPIO_ENABLE, 0)
        self.tracker.write(GPIO_ENABLE1, 0)

    def avancar(self, timeout: float = 30.0) -> bool:
        """Modo por passos: deixa o firmware correr até à próxima paragem do relógio.

        Volta com o QEMU parado, com `t_virtual` no tempo dessa paragem e com o rasto
        dos GPIO já lido até lá. False se o QEMU terminou ou não parou a tempo.
        """
        if not self.passos or self._qmp is None or not self.running():
            return False
        alvo = self.paragens + 1
        pf, t0 = self.perfil, time.perf_counter()
        self._qmp.esquecer_evento("STOP")
        self._qmp.cmd("cont")
        t1 = time.perf_counter()
        if not self._qmp.esperar_evento("STOP", timeout):
            return False
        t2 = time.perf_counter()
        with self._cond_passo:
            self._cond_passo.wait_for(lambda: self.paragens >= alvo or not self.running(), timeout)
            ok = self.paragens >= alvo
        t3 = time.perf_counter()
        # Onde vai o tempo de cada passo (`pcbsim simular --perfil`).
        pf["cont"] += t1 - t0
        pf["ate_stop"] += t2 - t1
        pf["rasto"] += t3 - t2
        pf["passos"] += 1
        return ok

    def _connect_serial(self, timeout: float = 10.0, ponto: "plataforma.Ponto | None" = None) -> socket.socket:
        ponto = ponto or self.serial_socket
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.proc and self.proc.poll() is not None:
                err = self.proc.stderr.read() if self.proc.stderr else ""
                raise QemuError(f"o QEMU terminou ao arrancar: {err.strip()[-2000:]}")
            s = ponto.tentar()
            if s is not None:
                return s
        self.stop()
        raise QemuError("o QEMU não abriu a porta série a tempo")

    def _read_serial(self, sock: socket.socket | None = None) -> None:
        sock = sock or self._sock
        assert sock
        buf = b""
        while True:
            try:
                chunk = sock.recv(4096)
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

    def _read_trace(self, linhas=None) -> None:
        assert self.proc and self.proc.stderr
        if linhas is None:
            linhas = self._registo.linhas(self.proc)
        for line in linhas:
            if line.startswith("memory_region_ops_write"):
                self.escritas_mmio += 1
                if line.endswith("'esp32.gpio'\n"):  # filtro rápido antes da regex
                    self.tracker.feed_line(line)
                elif line.endswith("twai'\n"):
                    self.tracker.feed_twai(line)
            elif line.startswith("pcbsim-passo "):
                # Paragem do relógio: tudo o que o firmware escreveu antes já passou por aqui.
                try:
                    _, n, ns = line.split()
                    with self._cond_passo:
                        self.paragens, self.t_virtual = int(n), int(ns) / 1e9
                        self._cond_passo.notify_all()
                except ValueError:
                    pass
            else:
                self.stderr_tail = (self.stderr_tail + [line.rstrip()])[-20:]
        if linhas is not self.proc.stderr:
            linhas.close()  # o pipe do registo (Windows)
        with self._cond_passo:
            self._cond_passo.notify_all()

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
            if os.name == "nt":
                # Fomos nós que o parámos. No Windows isso dá o código 1, como um erro do QEMU; fica o
                # -15 do SIGTERM dos outros sistemas, que é o que diz "parado de propósito" a quem pergunta.
                self.proc.returncode = -15
        if self._qmp is not None:
            self._qmp.close()
            self._qmp = None
        vigia = getattr(self, "_vigia_proc", None)
        if vigia is not None and vigia.poll() is None:
            vigia.kill()
            vigia.wait()
        if self._usb_sock:
            try:
                self._usb_sock.close()
            except OSError:
                pass
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
        for ponto in (self.serial_socket, self.usb_socket, self.qmp_socket):
            ponto.fechar()
        self._registo.fechar()
        shutil.rmtree(self._tmp, ignore_errors=True)

    def elapsed(self) -> float:
        return time.monotonic() - self.started_at if self.started_at else 0.0
