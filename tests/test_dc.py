"""Solução DC da placa inteira (dc.py): tensões, correntes e potências."""

from pathlib import Path

import pytest
from test_entradas import EX, _amb_pot, _RunnerFalso

from pcbsim.sim import Simulacao


def _resolver(amb, nivel):
    en, pl = amb.energia, amb.dc
    est = en.passo({g: nivel for g in en.consumo_gpio})
    return pl.resolver({g: nivel for g in pl.gpio_net}, est.tensoes, est)


def test_blink_led_aceso_e_apagado():
    _, amb = _amb_pot(EX / "blink" / "blink.pcb_sim")
    apagado, aceso = _resolver(amb, "0"), _resolver(amb, "1")
    assert apagado.componentes["D1"]["i_a"] == pytest.approx(0, abs=1e-6)
    assert aceso.componentes["D1"]["i_a"] == pytest.approx(0.0042, abs=3e-4)  # o mesmo que o modelo por GPIO
    assert aceso.componentes["R1"]["i_a"] == pytest.approx(aceso.componentes["D1"]["i_a"], rel=1e-3)
    # Lei de Kirchhoff: tensão no pino 1 do R1 = tensão do GPIO2 (menos a queda no driver).
    assert aceso.tensao("/LED_STATUS") == pytest.approx(3.3 - 25 * aceso.componentes["D1"]["i_a"], abs=1e-3)
    assert aceso.tensao("+3V3") == pytest.approx(3.3) and aceso.tensao("GND") == 0.0
    # Potência: R·I² na resistência, Vf·I no LED, o consumo do MCU.
    r1 = aceso.componentes["R1"]
    assert r1["p_w"] == pytest.approx(r1["i_a"] ** 2 * 330, rel=1e-6)
    assert aceso.componentes["U1"]["p_w"] == pytest.approx(3.3 * 0.05, rel=0.05)
    assert aceso.potencia_total() > apagado.potencia_total()


def test_pino_solto_fica_flutuante():
    _, amb = _amb_pot(EX / "blink" / "blink.pcb_sim")
    s = amb.dc.resolver({})
    # O GPIO solto com o LED para a massa fica a 0 V (pela resistência), não flutuante.
    assert s.tensao("/LED_STATUS") == pytest.approx(0, abs=1e-3)
    # Um pino do MCU que não liga a nada simulável não tem tensão definida.
    soltas = [n for n, v in s.nets.items() if v is None]
    assert soltas and all(n not in amb.dc.rails for n in soltas)


def test_reles_com_opto_e_transistor():
    _, amb = _amb_pot(EX / "reles-4-canais")
    ligados, desligados = _resolver(amb, "0"), _resolver(amb, "1")  # ativos a 0
    for k in ("K1", "K2", "K3", "K4"):
        assert ligados.componentes[k]["i_a"] == pytest.approx(5.0 / 70, rel=0.05)
        assert desligados.componentes[k]["i_a"] == pytest.approx(0, abs=1e-5)
    # O opto passa a corrente do LED (CTR) para a base do transístor que fecha o relé.
    assert ligados.componentes["U5"]["ic_a"] > 1e-3 and ligados.componentes["Q2"]["vce_v"] < 0.3
    # O fusível F1 passa a alimentação toda: a corrente vem da energia.
    assert ligados.componentes["F1"]["i_a"] > 4 * 0.07 and ligados.componentes["F1"]["p_w"] > 0
    assert ligados.componentes["U1"]["p_w"] > 0  # regulador
    assert ligados.convergiu and desligados.convergiu


def test_simulacao_da_a_solucao_com_o_estado_dos_gpios():
    _, amb = _amb_pot(EX / "blink" / "blink.pcb_sim")
    sim = Simulacao(amb, Path("/nao/existe.bin"), qemu="/bin/true")
    sim.runner = _RunnerFalso()
    sim.passo_energia(0)
    assert sim.solucao_dc().componentes["D1"]["i_a"] == pytest.approx(0, abs=1e-6)  # tudo em entrada
    st = sim.runner.tracker.state
    st.enable |= 1 << 2
    st.out |= 1 << 2
    s = sim.solucao_dc()
    assert s.componentes["D1"]["i_a"] > 3e-3
    assert s.componentes["U1"]["gpios"]["GPIO2"]["i_a"] == pytest.approx(s.componentes["D1"]["i_a"], rel=1e-3)
    d = s.para_dict()
    assert d["nets"]["+3V3"] == 3.3 and "D1" in d["componentes"]
