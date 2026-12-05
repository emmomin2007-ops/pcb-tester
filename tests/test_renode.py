"""STM32 no Renode (renode.py): monitor, leitura dos GPIO, entradas e o MCU na placa.

Os testes com o Renode a sério só correm com PCBSIM_RENODE_ELF=<firmware.elf> (o blink do
scripts/teste-renode, PD12 a mudar a cada 250 ms) e o Renode instalado."""

import os
import socket
import threading
import time
from pathlib import Path

import pytest

from pcbsim import board, renode
from pcbsim.netlist import Component, Netlist, Pin


class _RenodeFalso:
    """Monitor do Renode a fingir: memória dos GPIO, RunFor, OnGPIO e UART."""

    def __init__(self, uarts=("usart2",)):
        self.mem: dict[int, int] = {}
        self.ongpio: list[tuple[str, int, bool]] = []
        self.cmds: list[str] = []
        self.runfor = 0
        self.uarts = uarts
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(1)
        self.porto = self.srv.getsockname()[1]
        threading.Thread(target=self._servir, daemon=True).start()

    def _resp(self, c: str) -> str:
        self.cmds.append(c)
        p = c.split()
        if c.startswith("sysbus ReadDoubleWord"):
            return f"0x{self.mem.get(int(p[2], 16), 0):08X}"
        if c.startswith("emulation RunFor"):
            self.runfor += 1
            return ""
        if "OnGPIO" in c:
            self.ongpio.append((p[0].split(".")[1][-1], int(p[2]), p[3] == "true"))
            return ""
        if "CreateFileBackend" in c:
            nome = p[0].split(".")[1]
            return "" if nome in self.uarts else f"Could not find peripheral sysbus.{nome}"
        return ""

    def _servir(self):
        s, _ = self.srv.accept()
        s.sendall(b"Renode, version 1.17.1\n\x1b[1m(monitor) \x1b[0m")
        buf = b""
        while True:
            d = s.recv(4096)
            if not d:
                return
            buf += d
            while b"\n" in buf:
                linha, buf = buf.split(b"\n", 1)
                c = linha.decode().strip()
                if c == "quit":
                    return
                r = self._resp(c)
                s.sendall(c.encode() + b"\r\n" + (r.encode() + b"\r\n" if r else b"") + b"(machine-0) ")


class _Proc:
    def poll(self):
        return None

    def wait(self, timeout=None):
        return 0


def _runner(falso, gpios, familia="stm32f4", mudancas=None):
    r = renode.RenodeRunner("/x.elf", familia, gpios, renode=["renode"],
                            on_gpio=(lambda st, g, n: mudancas.append((g, n))) if mudancas is not None else None)
    r.proc = _Proc()
    r.mon = renode.Monitor(falso.porto)
    return r


def test_nomes_dos_pinos_e_familias():
    assert board.stm32_gpio("PA0") == 0 and board.stm32_gpio("PC13") == 45 and board.stm32_gpio("PB12/SPI2_NSS") == 28
    assert board.stm32_gpio("VDD") is None and board.stm32_gpio("PA16") is None
    assert board.nome_gpio("stm32f4", 45) == "PC13" and board.nome_gpio("esp32", 2) == "GPIO2"
    assert renode._ns(0.001) == "00:00:00.0010000" and renode._ns(3725.5) == "01:02:05.5000000"
    u = Component("U1", "STM32F407VGTx", "MCU_ST_STM32F4:STM32F407VGTx",
                  pins={"1": Pin("1", "PE2", "/A"), "2": Pin("2", "PC13", "/LED"), "3": Pin("3", "VDD", "+3V3")})
    nl = Netlist({"U1": u})
    mcu = board.find_mcu(nl)
    assert mcu.familia == "stm32f4" and mcu.gpio_por_pino == {"1": 66, "2": 45}
    dois = Netlist({"U1": Component("U1", "STM32H747XIH6", "MCU_ST_STM32H7:STM32H747XIHx")})
    assert board.find_mcu(dois) is None and "dois núcleos" in board._outro_mcu(dois)[1]
    assert board.find_mcu(Netlist({"U1": Component("U1", "STM32L476RGTx", "")})) is None


def test_saidas_pelos_registos_e_entradas_por_ongpio():
    falso = _RenodeFalso()
    mudancas = []
    r = _runner(falso, [45, 3, 5], mudancas=mudancas)  # PC13, PA3, PA5
    try:
        r.niveis_iniciais = {3: 1}
        r._configurar()
        assert r.uarts == ["usart2"]
        assert any(c.startswith("machine LoadPlatformDescription @platforms/cpus/stm32f4.repl") for c in falso.cmds)
        assert "sysbus.nvic Frequency 168000000" in falso.cmds
        assert ("A", 3, True) in falso.ongpio
        # O firmware põe o PC13 e o PA5 em saída (MODER = 01) e o PC13 a 1.
        falso.mem[0x40020800] = 1 << 26  # GPIOC MODER: pino 13
        falso.mem[0x40020814] = 1 << 13  # GPIOC ODR
        falso.mem[0x40020000] = (1 << 10) | (2 << 4)  # GPIOA: PA5 saída, PA2 alternativa (UART)
        falso.mem[0x4002000C] = 1 << 2  # GPIOA PUPDR: PA1 com pull-up
        assert r.avancar() and falso.runfor == 1 and r.t_virtual == pytest.approx(0.001)
        st = r.tracker.state
        assert st.is_output(45) and st.level(45) == 1 and st.is_output(5) and st.level(5) == 0 and not st.is_output(2)
        assert (45, 1) in mudancas and (5, 0) in mudancas
        assert ("A", 1, True) in falso.ongpio  # a entrada solta segue o pull-up do firmware
        mudancas.clear()
        falso.mem[0x40020814] = 0
        r.avancar()
        assert mudancas == [(45, 0)]
        r.set_inputs({3: 0, 1: 0})  # o circuito impõe-se ao pull-up
        assert ("A", 3, False) in falso.ongpio and ("A", 1, False) in falso.ongpio
        n = len(falso.ongpio)
        r.set_inputs({3: 0, 1: 0})
        assert len(falso.ongpio) == n  # sem mudanças, nada se manda
        r.hold_reset()
        assert r.em_reset and not st.is_output(45)
        r.reset()
        assert not r.em_reset and "machine Reset" in falso.cmds
    finally:
        r.stop()


def test_f1_tem_outros_registos():
    falso = _RenodeFalso(uarts=())
    r = _runner(falso, [13 + 32], familia="stm32f1")  # PC13 (Blue Pill)
    try:
        r._configurar()
        assert any("stm32f103.repl" in c for c in falso.cmds) and r.uarts == []
        base = 0x40010800 + 2 * 0x400
        falso.mem[base + 4] = 0b0010 << ((13 - 8) * 4)  # CRH: MODE = 10 (2 MHz), CNF = 00 (saída)
        falso.mem[base + 0xC] = 1 << 13
        r.avancar()
        assert r.tracker.state.is_output(45) and r.tracker.state.level(45) == 1
        falso.mem[base + 4] = 0b1010 << ((13 - 8) * 4)  # CNF1 = 1: função alternativa, não é GPIO
        r.avancar()
        assert not r.tracker.state.is_output(45)
    finally:
        r.stop()


_ELF = os.environ.get("PCBSIM_RENODE_ELF")


@pytest.mark.skipif(not _ELF or renode.encontrar() is None, reason="sem PCBSIM_RENODE_ELF ou sem o Renode")
def test_blink_no_renode_a_serio():
    mud = []
    r = renode.RenodeRunner(_ELF, "stm32f4", [3 * 16 + 12], on_gpio=lambda st, g, n: mud.append((r.t_virtual, g, n)))
    r.start()
    try:
        for _ in range(1100):
            assert r.avancar()
        subidas = [t for t, g, n in mud if g == 60 and n == 1]
        assert len(subidas) >= 2 and subidas[1] - subidas[0] == pytest.approx(0.5, abs=0.01)
    finally:
        r.stop()
