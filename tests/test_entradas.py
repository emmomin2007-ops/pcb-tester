"""Entradas (botões, interruptores) a chegar ao firmware pelo registo GPIO_IN."""

import os
import shutil
from pathlib import Path

import pytest

from pcbsim import kicad, qemu
from pcbsim.cli import build_environment
from pcbsim.sim import InputModel, Simulacao

EX = Path(__file__).resolve().parent.parent / "examples"
RELES = EX / "reles-4-canais" / "reles-4-canais.kicad_sch"


def _qemu_com_entradas() -> str | None:
    for c in (os.environ.get("PCBSIM_QEMU_ENTRADAS"), str(qemu.QEMU_PCBSIM_HOME / "bin" / "qemu-system-xtensa")):
        if c and Path(c).exists():
            return c
    return None


def test_botoes_da_placa_de_reles():
    """Na PCB, SW1 liga o EN à massa (reset) e SW2 liga o IO0 à massa."""
    amb, _, _ = build_environment(kicad.load(RELES, use_kicad_cli=False), RELES)
    b = {p.ref: p for p in amb.perifericos if p.tipo in ("botao", "reset")}
    assert b["SW1"].tipo == "reset" and b["SW1"].gpio == -1
    assert b["SW2"].tipo == "botao" and b["SW2"].gpio == 0 and b["SW2"].ativo == "baixo"
    assert b["SW2"].detalhes["pull"] == "interno"
    # O aviso de que o esquemático e a PCB não batem certo continua (e não duplica).
    assert sum("SW2" in a.mensagem for a in amb.avisos) == 1


class _RunnerFalso:
    def __init__(self):
        self.entradas, self.niveis, self.resets = True, [], 0
        self.tracker = qemu.GpioTracker()

    def running(self):
        return True

    def elapsed(self):
        return 0.0

    def set_inputs(self, n):
        self.niveis.append(dict(n))
        return True

    def reset(self):
        self.resets += 1

    def hold_reset(self):
        self.parado = True


def test_premir_muda_o_gpio_e_o_reset_reinicia():
    amb, _, _ = build_environment(kicad.load(RELES, use_kicad_cli=False), RELES)
    sim = Simulacao(amb, Path("/nao/existe.bin"), qemu="/bin/true")
    sim.runner = _RunnerFalso()
    sim._marcar_entradas()
    sw2 = next(m for m in sim.models if m.p.ref == "SW2")
    assert isinstance(sw2, InputModel) and sw2.card()["firmware"]
    assert sim._niveis() == {0: 1}  # solto: o pull-up põe o IO0 a 1
    sim.entrada("SW2", True)
    assert sim.runner.niveis[-1] == {0: 0}
    sim.entrada("SW2", False)
    assert sim.runner.niveis[-1] == {0: 1}
    sim.entrada("SW1", True)
    assert sim.runner.resets == 0 and sim.runner.parado  # parado enquanto se carrega; arranca ao largar
    sim.entrada("SW1", False)
    assert sim.runner.resets == 1


@pytest.mark.skipif(_qemu_com_entradas() is None, reason="sem o QEMU com o patch das entradas")
def test_qemu_com_patch_le_o_nivel_no_gpio_in(tmp_path):
    flash = tmp_path / "vazia.bin"
    flash.write_bytes(b"\xff" * (4 * 1024 * 1024))
    r = qemu.QemuRunner(flash, qemu=_qemu_com_entradas())
    r.niveis_iniciais = {4: 1, 34: 1}
    r.start()
    try:
        assert r.entradas
        ler = lambda: r._qmp.cmd("human-monitor-command", **{"command-line": "xp /2wx 0x3ff4403c"})
        palavras = ler().split()
        assert palavras[1] == "0x00000010" and palavras[2] == "0x00000004"  # GPIO4 e GPIO34 (bit 2 do IN1)
        r.set_inputs({4: 0, 13: 1})
        assert ler().split()[1] == "0x00002000"
    finally:
        r.stop()


@pytest.mark.skipif(not (qemu.find_qemu() and shutil.which(qemu.find_qemu() or "")), reason="sem QEMU")
def test_qemu_oficial_arranca_sem_entradas(tmp_path):
    """Com o QEMU oficial continua tudo a funcionar; só as entradas não chegam ao firmware."""
    exe = qemu.find_qemu()
    if _qemu_com_entradas() == exe:
        pytest.skip("o QEMU encontrado já tem o patch")
    flash = tmp_path / "vazia.bin"
    flash.write_bytes(b"\xff" * (4 * 1024 * 1024))
    r = qemu.QemuRunner(flash, qemu=exe)
    r.start()
    try:
        assert not r.entradas and r.set_inputs({4: 1}) is False
    finally:
        r.stop()
