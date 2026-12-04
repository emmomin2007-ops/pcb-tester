"""Testes de regressão do patch do QEMU no ESP32-S3, por qtest (registos, sem firmware).

Cobrem os modelos do pcbsim no S3: GP-SPI2 com o AMC131M03, o nó CAN no barramento
do TWAI, a porta série do USB-Serial-JTAG e o ADC (bloco SENS).
"""

import json
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path

import pytest

from pcbsim import qemu
from test_entradas import _qemu_com_entradas

_QEMU = _qemu_com_entradas()
pytestmark = pytest.mark.skipif(
    not (_QEMU and qemu.tem_relogio(_QEMU)), reason="sem o QEMU com o patch atual do pcbsim (S3)"
)

GPIO, SENS, SPI2, TWAI, USB = 0x60004000, 0x60008800, 0x60024000, 0x6002B000, 0x60038000
AMC, CAN = "/machine/soc/pcbsim-amc", "/machine/soc/pcbsim-can"


class _QtestS3:
    def __init__(self, exe, pasta):
        flash = pasta / "vazia.bin"
        flash.write_bytes(b"\xff" * (8 * 1024 * 1024))
        # No macOS o tmp_path do pytest é longo demais para um socket unix (104 bytes).
        self._curta = curta = Path(tempfile.mkdtemp(prefix="pcbs3", dir="/tmp"))
        qt_sock, qmp_sock, usb_sock = curta / "qt.sock", curta / "qmp.sock", curta / "usb.sock"
        efuse = qemu.efuse_s3(str(curta / "efuse.bin"))
        srv = socket.socket(socket.AF_UNIX)
        srv.bind(str(qt_sock))
        srv.listen(1)
        srv.settimeout(20)
        self.proc = subprocess.Popen(
            [exe, "-machine", "esp32s3", "-accel", "qtest", "-qtest", f"unix:{qt_sock}", "-display", "none",
             "-nic", "none", "-drive", f"file={flash},if=mtd,format=raw",
             "-drive", f"file={efuse},if=none,format=raw,id=efuse",
             "-global", "driver=nvram.esp32s3.efuse,property=drive,value=efuse",
             "-chardev", f"socket,id=pcbsim-usb,path={usb_sock},server=on,wait=off",
             "-qmp", f"unix:{qmp_sock},server=on,wait=off"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        c, _ = srv.accept()
        self._qt = c.makefile("rw")
        self._qmp = self._liga(qmp_sock).makefile("rw")
        self._qmp.readline()
        self.qmp("qmp_capabilities")
        self.usb = self._liga(usb_sock)
        self.usb.settimeout(5)

    @staticmethod
    def _liga(caminho):
        for _ in range(100):
            try:
                s = socket.socket(socket.AF_UNIX)
                s.connect(str(caminho))
                return s
            except OSError:
                time.sleep(0.05)
        raise AssertionError(f"não liguei a {caminho}")

    def _cmd(self, linha):
        self._qt.write(linha + "\n")
        self._qt.flush()
        while True:
            r = self._qt.readline().strip()
            if not r.startswith("IRQ"):
                return r

    def w(self, end, valor):
        assert self._cmd(f"writel {end:#x} {valor:#x}") == "OK"

    def r(self, end):
        return int(self._cmd(f"readl {end:#x}").split()[1], 16)

    def passo(self, ns):
        assert self._cmd(f"clock_step {ns}").startswith("OK")

    def qmp(self, ex, **args):
        self._qmp.write(json.dumps({"execute": ex, "arguments": args} if args else {"execute": ex}) + "\n")
        self._qmp.flush()
        while True:
            r = json.loads(self._qmp.readline())
            if "event" not in r:
                assert "error" not in r, r
                return r.get("return")

    def pos(self, caminho, prop, valor):
        self.qmp("qom-set", path=caminho, property=prop, value=valor)

    def le(self, caminho, prop):
        return self.qmp("qom-get", path=caminho, property=prop)

    def fechar(self):
        self.proc.kill()
        self.proc.wait()
        self.usb.close()
        shutil.rmtree(self._curta, ignore_errors=True)


@pytest.fixture
def s3(tmp_path):
    q = _QtestS3(_QEMU, tmp_path)
    yield q
    q.fechar()


# --- GP-SPI2 + AMC131M03 --------------------------------------------------------------------

def _crc(dados):
    crc = 0xFFFF
    for b in dados:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def _frame(q, cmd=0x0000, dado=0x0000):
    """Uma frame de 5 palavras de 24 bits (15 bytes) pelo GP-SPI2; devolve os bytes recebidos."""
    tx = [cmd >> 8, cmd & 0xFF, 0, dado >> 8, dado & 0xFF] + [0] * 10
    for i in range(4):
        q.w(SPI2 + 0x98 + 4 * i, int.from_bytes(bytes(tx[4 * i:4 * i + 4] + [0] * (4 - len(tx[4 * i:4 * i + 4]))), "little"))
    q.w(SPI2 + 0x1C, 15 * 8 - 1)
    q.w(SPI2 + 0x00, 1 << 24)  # USR
    assert q.r(SPI2 + 0x00) & (1 << 24) == 0  # a transferência acabou
    rx = b"".join(q.r(SPI2 + 0x98 + 4 * i).to_bytes(4, "little") for i in range(4))
    return rx[:15]


def _palavra(rx, i):
    return int.from_bytes(rx[3 * i:3 * i + 3], "big")


def test_amc_desligado_responde_ff(s3):
    assert _frame(s3) == b"\xff" * 15  # sem "pcbsim-ativo" o MISO fica em pull-up


def test_amc_registos_conversao_e_crc(s3):
    s3.pos(AMC, "pcbsim-ativo", True)
    s3.pos(AMC, "pcbsim-ain0-uv", 600000)  # 0,6 V = meia escala de ±1,2 V
    s3.pos(AMC, "pcbsim-ain1-uv", -300000)
    s3.pos(AMC, "pcbsim-drdy", 5)
    assert _palavra(_frame(s3), 0) >> 8 == 0xFF20  # resposta típica logo após o reset
    _frame(s3, 0xA000)  # RREG ID
    rx = _frame(s3)
    assert _palavra(rx, 0) >> 8 == 0x2310  # ID do AMC131M03 (3 canais)
    # STATUS ainda com SEC_FAIL: o lado isolado só arranca com DCDC_EN
    _frame(s3, 0xA000 | (0x01 << 7))
    assert (_palavra(_frame(s3), 0) >> 8) & (1 << 6)
    _frame(s3, 0x6000 | (0x31 << 7), 0x0001)  # WREG DCDC_CTRL = 1
    s3.passo(300_000)  # OSR 1024 a 4,096 MHz: uma amostra a cada 250 µs
    assert s3.r(GPIO + 0x3C) >> 5 & 1 == 0  # /DRDY a 0: há amostra nova
    rx = _frame(s3)
    assert _palavra(rx, 1) == 0x400000  # 0,6 V × 2^23 / 1,2 V
    assert _palavra(rx, 2) == (-0x200000) & 0xFFFFFF
    assert _palavra(rx, 4) >> 8 == _crc(rx[:12])
    assert s3.r(GPIO + 0x3C) >> 5 & 1 == 1  # ler a frame larga o /DRDY
    assert "dcdc=1" in s3.le(AMC, "pcbsim-estado")


# --- CAN (TWAI = SJA1000 em modo PeliCAN, registos de 4 em 4 bytes) ---------------------------

def _twai(q, reg, valor=None):
    if valor is None:
        return q.r(TWAI + 4 * reg)
    q.w(TWAI + 4 * reg, valor)


def test_can_recebe_e_envia(s3):
    _twai(s3, 0x1F, 0x80)  # PeliCAN
    _twai(s3, 0x00, 0x01)  # modo de reset: filtros
    for i in range(4):
        _twai(s3, 0x10 + i, 0x00)  # código de aceitação
        _twai(s3, 0x14 + i, 0xFF)  # máscara: aceita tudo
    _twai(s3, 0x00, 0x00)  # modo normal
    s3.pos(CAN, "pcbsim-ativo", True)
    s3.pos(CAN, "pcbsim-enviar", "123#0A0B")
    assert _twai(s3, 0x02) & 1  # RBS: há uma mensagem no buffer
    assert [_twai(s3, r) for r in range(0x10, 0x15)] == [0x02, 0x24, 0x60, 0x0A, 0x0B]
    _twai(s3, 0x01, 0x04)  # RRB: liberta o buffer
    assert _twai(s3, 0x02) & 1 == 0
    # O firmware envia 0x321 com 2 bytes: chega ao nó do pcbsim
    for r, v in zip(range(0x10, 0x15), [0x02, 0x321 >> 3, (0x321 & 7) << 5, 0x55, 0xAA]):
        _twai(s3, r, v)
    _twai(s3, 0x01, 0x01)  # TR
    recebidas = s3.le(CAN, "pcbsim-recebidas")
    assert recebidas.endswith(":321#55AA"), recebidas
    assert s3.le(CAN, "pcbsim-recebidas") == ""  # ler esvazia a lista


def test_can_periodicos_seguem_o_tempo_virtual(s3):
    _twai(s3, 0x1F, 0x80)
    _twai(s3, 0x00, 0x01)
    for i in range(4):
        _twai(s3, 0x14 + i, 0xFF)
    _twai(s3, 0x00, 0x00)
    s3.pos(CAN, "pcbsim-ativo", True)
    s3.pos(CAN, "pcbsim-periodicos", "100#01@50")
    assert s3.le(CAN, "pcbsim-periodicos") == "100#01@50"
    s3.passo(1)  # a primeira sai logo
    for _ in range(4):  # 0, 50, 100 e 150 ms
        assert _twai(s3, 0x02) & 1 and _twai(s3, 0x13) == 0x01
        _twai(s3, 0x01, 0x04)
        assert _twai(s3, 0x02) & 1 == 0  # e mais nenhuma até ao próximo período
        s3.passo(50_000_000)
    with pytest.raises(AssertionError):
        s3.pos(CAN, "pcbsim-periodicos", "100#01")  # falta o período


# --- USB-Serial-JTAG (porta série) ------------------------------------------------------------

def test_usb_serie_nos_dois_sentidos(s3):
    for b in b"ola\n":
        s3.w(USB + 0x00, b)
    assert s3.r(USB + 0x04) & 0b10  # ainda há espaço na FIFO IN
    s3.w(USB + 0x04, 1)  # WR_DONE: manda ao "host"
    assert s3.usb.recv(64) == b"ola\n"
    assert s3.r(USB + 0x08) & (1 << 3)  # SERIAL_IN_EMPTY
    s3.passo(1_000_000)
    assert s3.r(USB + 0x08) & (1 << 1) and s3.r(USB + 0x24) >= 1  # SOF a cada ms
    s3.usb.sendall(b"ok")
    for _ in range(100):
        if s3.r(USB + 0x04) & 0b100:  # SERIAL_OUT_EP_DATA_AVAIL
            break
        time.sleep(0.02)
    assert bytes([s3.r(USB + 0x00), s3.r(USB + 0x00)]) == b"ok"
    assert s3.r(USB + 0x04) & 0b100 == 0


# --- ADC (bloco SENS, modo RTC) ---------------------------------------------------------------

def _adc1(q, gpio):
    ch = gpio - 1  # ADC1: GPIO1..10
    q.w(SENS + 0x14, 3 << (2 * ch))  # 12 dB: até ~3,1 V
    q.w(SENS + 0x0C, 1 << (19 + ch))  # EN_PAD, START a 0
    q.w(SENS + 0x0C, 1 << (19 + ch) | 1 << 17)  # START
    v = q.r(SENS + 0x0C)
    assert v & (1 << 16)  # DONE
    return v & 0xFFFF


def test_adc_do_s3(s3):
    gpio = "/machine/soc/gpio"
    codigos = []
    for mv in (0, 500, 1000, 2000, 2800, 3500):  # com 12 dB satura perto de 3 V
        s3.pos(gpio, "pcbsim-adc", f"4={mv}")
        codigos.append(_adc1(s3, 4))
    assert codigos[0] == 0 and codigos[-1] == 4095
    assert codigos == sorted(codigos) and len(set(codigos)) == len(codigos)
    # Com a calibração do eFuse (1123 a 850 mV) 1 V dá perto de 1123 × 1000 / 850
    assert abs(codigos[2] - 1321) < 60
    s3.w(SENS + 0x00, 1 << 28)  # DATA_INV
    s3.pos(gpio, "pcbsim-adc", "4=1000")
    assert _adc1(s3, 4) == 4095 - codigos[2]
