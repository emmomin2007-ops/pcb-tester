"""Ecrã SSD1306 e sensor SHT3x simulados no I2C0 (QEMU com o patch do pcbsim, por qtest)."""

import pytest

from test_entradas import _qemu_com_entradas
from test_qemu_interrupcoes import _Qtest

I2C = 0x3FF53000
ECRA, SENSOR = "/machine/soc/pcbsim-ecra", "/machine/soc/pcbsim-sensor"
RSTART, WRITE, READ, STOP = 0, 1, 2, 3

pytestmark = pytest.mark.skipif(_qemu_com_entradas() is None, reason="sem o QEMU com o patch do pcbsim")


@pytest.fixture
def qt(tmp_path):
    q = _Qtest(_qemu_com_entradas(), tmp_path)
    yield q
    q.fechar()


def _cmd(op, n=0, ack=True):
    return (op << 11) | (int(ack) << 8) | n


def _transacao(qt, cmds, enviar=()):
    qt.w(I2C + 0x18, (1 << 12) | (1 << 13))  # limpa as FIFOs
    qt.w(I2C + 0x18, 0)
    qt.w(I2C + 0x24, 0xFFFFFFFF)
    for b in enviar:
        qt.w(I2C + 0x1C, b)
    for i, c in enumerate(cmds):
        qt.w(I2C + 0x58 + 4 * i, c)
    qt.w(I2C + 0x04, (1 << 4) | (1 << 5))  # mestre + começar
    return not (qt.r(I2C + 0x20) & (1 << 10))  # sem ACK_ERR


def _escrever(qt, end, dados):
    dados = [end << 1, *dados]
    return _transacao(qt, [_cmd(RSTART), _cmd(WRITE, len(dados)), _cmd(STOP)], dados)


def _ler(qt, end, n):
    ok = _transacao(qt, [_cmd(RSTART), _cmd(WRITE, 1), _cmd(READ, n), _cmd(STOP)], [(end << 1) | 1])
    return ok, [qt.r(I2C + 0x1C) for _ in range(n)]


def _estado(qt):
    t = qt.qmp("qom-get", path=ECRA, property="pcbsim-estado")
    return dict(x.split("=") for x in t.split(","))


def test_ecra_so_responde_quando_esta_na_placa(qt):
    assert not _escrever(qt, 0x3C, [0x00, 0xAF])  # NACK
    qt.qmp("qom-set", path=ECRA, property="pcbsim-ativo", value=True)
    assert _escrever(qt, 0x3C, [0x00, 0xAF])
    assert _estado(qt)["ligado"] == "1"
    qt.qmp("qom-set", path=ECRA, property="pcbsim-endereco", value=0x3D)
    assert not _escrever(qt, 0x3C, [0x00, 0xAE]) and _escrever(qt, 0x3D, [0x00, 0xAE])
    assert _estado(qt)["ligado"] == "0"


def test_ecra_guarda_a_imagem(qt):
    qt.qmp("qom-set", path=ECRA, property="pcbsim-ativo", value=True)
    # Modo horizontal, colunas 0-127, páginas 0-7 (como a Adafruit_SSD1306 faz).
    assert _escrever(qt, 0x3C, [0x00, 0x20, 0x00, 0x21, 0, 127, 0x22, 0, 7, 0xA7])
    dados = [0xFF, 0x81] + [0] * 126 + [0x18]  # página 0 inteira e 1.º byte da página 1
    for i in range(0, len(dados), 24):  # a FIFO do I2C do ESP32 tem 32 bytes
        assert _escrever(qt, 0x3C, [0x40] + dados[i:i + 24])
    img = bytes.fromhex(qt.qmp("qom-get", path=ECRA, property="pcbsim-imagem"))
    assert len(img) == 1024 and img[:2] == b"\xff\x81" and img[128] == 0x18
    assert _estado(qt)["invertido"] == "1"
    # Modo página: B2 + coluna 0x05 escreve na página 2, coluna 5.
    assert _escrever(qt, 0x3C, [0x00, 0x20, 0x02, 0xB2, 0x05, 0x10])
    assert _escrever(qt, 0x3C, [0x40, 0x42])
    img = bytes.fromhex(qt.qmp("qom-get", path=ECRA, property="pcbsim-imagem"))
    assert img[2 * 128 + 5] == 0x42


def _crc(d):
    c = 0xFF
    for b in d:
        c ^= b
        for _ in range(8):
            c = ((c << 1) ^ 0x31) & 0xFF if c & 0x80 else (c << 1) & 0xFF
    return c


def test_sensor_de_temperatura_e_humidade(qt):
    assert not _escrever(qt, 0x44, [0x24, 0x00])
    qt.qmp("qom-set", path=SENSOR, property="pcbsim-ativo", value=True)
    qt.qmp("qom-set", path=SENSOR, property="pcbsim-temperatura", value=31500)
    qt.qmp("qom-set", path=SENSOR, property="pcbsim-humidade", value=62000)
    assert _escrever(qt, 0x44, [0x24, 0x00])  # medição única, repetibilidade alta
    ok, d = _ler(qt, 0x44, 6)
    assert ok and _crc(d[:2]) == d[2] and _crc(d[3:5]) == d[5]
    t = -45 + 175 * ((d[0] << 8) | d[1]) / 65535
    rh = 100 * ((d[3] << 8) | d[4]) / 65535
    assert abs(t - 31.5) < 0.01 and abs(rh - 62.0) < 0.01


def test_runner_ativa_o_ecra_e_o_sensor(tmp_path):
    from pcbsim import qemu

    flash = tmp_path / "vazia.bin"
    flash.write_bytes(b"\xff" * (4 * 1024 * 1024))
    r = qemu.QemuRunner(flash, qemu=_qemu_com_entradas())
    r.i2c_inicial = {"ecra": {"ativo": True, "endereco": 0x3D}, "sensor": {"ativo": False}}
    r.start()
    try:
        assert r.i2c
        c = r._i2c_paths
        assert r._qmp.cmd("qom-get", path=c["ecra"], property="pcbsim-ativo") is True
        assert r._qmp.cmd("qom-get", path=c["ecra"], property="pcbsim-endereco") == 0x3D
        assert r._qmp.cmd("qom-get", path=c["sensor"], property="pcbsim-ativo") is False
        estado, img = r.ler_ecra()
        assert estado["ligado"] == 0 and img == bytes(1024)
        assert r.ler_ecra(estado["versao"])[1] is None  # sem mudanças, não volta a ler a imagem
        assert r.set_i2c("sensor", ativo=True, temperatura_c=30.25, humidade=40)
        assert r._qmp.cmd("qom-get", path=c["sensor"], property="pcbsim-temperatura") == 30250
    finally:
        r.stop()
