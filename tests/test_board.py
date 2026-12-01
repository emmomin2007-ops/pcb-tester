from pathlib import Path

from pcbsim import board, kicad
from pcbsim.netlist import Component, Netlist, Pin

EXAMPLE = Path(__file__).parent.parent / "examples" / "blink" / "blink.kicad_sch"


def test_gpio_por_nome():
    assert board.esp32_gpio("IO2") == 2
    assert board.esp32_gpio("GPIO13") == 13
    assert board.esp32_gpio("TXD0/IO1") == 1
    assert board.esp32_gpio("SENSOR_VP") == 36
    assert board.esp32_gpio("EN") is None


def test_exemplo_blink():
    amb = board.analyse(kicad.load(EXAMPLE, use_kicad_cli=False))
    assert amb.mcu.ref == "U1"
    assert len(amb.perifericos) == 1
    led = amb.perifericos[0]
    assert (led.ref, led.gpio, led.ativo) == ("D1", 2, "alto")
    assert led.detalhes["resistencia"] == {"ref": "R1", "valor": "330"}
    assert led.detalhes["cor"] == "vermelho"
    assert not [a for a in amb.avisos if a.gravidade == "erro"]


def _nl(led_net_a, led_net_k, extra=()):
    u = Component("U1", "ESP32-WROOM-32", "x:ESP32-WROOM-32")
    u.pins["24"] = Pin("24", "IO2", "N1")
    u.pins["10"] = Pin("10", "IO34", "N34")
    d = Component("D1", "LED", "Device:LED")
    d.pins["1"] = Pin("1", "K", led_net_k)
    d.pins["2"] = Pin("2", "A", led_net_a)
    nl = Netlist(components={"U1": u, "D1": d})
    for c in extra:
        nl.components[c.ref] = c
    return nl


def test_led_sem_resistencia_e_erro():
    amb = board.analyse(_nl("N1", "GND"))
    assert amb.perifericos[0].gpio == 2
    assert any("sem resistência" in a.mensagem for a in amb.avisos)


def test_led_ativo_baixo():
    r = Component("R5", "1k", "Device:R", pins={"1": Pin("1", "", "+3V3"), "2": Pin("2", "", "NA")})
    amb = board.analyse(_nl("NA", "N1", [r]))
    p = amb.perifericos[0]
    assert (p.gpio, p.ativo) == (2, "baixo")


def test_gpio_so_entrada():
    amb = board.analyse(_nl("N34", "GND"))
    assert any("só funciona como entrada" in a.mensagem for a in amb.avisos)
