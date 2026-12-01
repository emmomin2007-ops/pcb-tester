"""Placas reais tiradas do GitHub (ver examples/*/ORIGEM.md)."""
from pathlib import Path

import pytest

from pcbsim import board, kicad, kicad_pcb

EX = Path(__file__).parent.parent / "examples"
RELES = EX / "reles-4-canais"


@pytest.fixture(scope="module")
def reles():
    return board.analyse(kicad.load(RELES / "reles-4-canais.kicad_sch", use_kicad_cli=False))


def test_reles_leds_via_optoacoplador(reles):
    leds = {p.ref: p for p in reles.perifericos if p.tipo == "led" and p.gpio >= 0}
    assert {r: (p.gpio, p.ativo) for r, p in leds.items()} == {
        "D2": (21, "baixo"), "D4": (19, "baixo"), "D6": (18, "baixo"), "D8": (5, "baixo"),
    }
    # a resistência está do outro lado do LED do PC817: não pode dar erro
    assert not [a for a in reles.avisos if a.gravidade == "erro"]
    assert leds["D2"].detalhes["resistencia"]["ref"] == "R9"


def test_reles_e_cargas(reles):
    reles_ = {p.ref: (p.gpio, p.ativo, p.detalhes.get("transistor")) for p in reles.perifericos if p.tipo == "rele"}
    assert reles_ == {"K1": (21, "baixo", "Q2"), "K2": (19, "baixo", "Q3"), "K3": (18, "baixo", "Q4"), "K4": (5, "baixo", "Q5")}
    cargas = {p.ref: p for p in reles.perifericos if p.tipo == "carga"}
    assert set(cargas) == {"J1", "J2", "J3", "J4"}
    assert cargas["J1"].local == "externo"
    assert cargas["J1"].detalhes["terminais"] == {"NO": "J1.1", "COM": "J1.2", "NC": "J1.3"}


def test_reles_fonte_usb_e_led_de_alimentacao(reles):
    fonte = [p for p in reles.perifericos if p.tipo == "fonte"]
    assert len(fonte) == 1 and fonte[0].ref == "USB1" and fonte[0].detalhes["tensao_v"] == 5.0
    d1 = next(p for p in reles.perifericos if p.ref == "D1")
    assert (d1.gpio, d1.ativo) == (-1, "sempre")


@pytest.mark.skipif(kicad.find_kicad_cli() is None, reason="kicad-cli não instalado")
def test_reles_conectividade_igual_ao_kicad():
    sch = RELES / "reles-4-canais.kicad_sch"
    a, b = kicad.load(sch, use_kicad_cli=False), kicad.load(sch, use_kicad_cli=True)

    def groups(nl):
        return sorted(sorted(f"{r}.{p}" for r, p in m) for m in nl.nets.values())

    assert groups(a) == groups(b)


def test_pcb_reles():
    pcb = kicad_pcb.parse_pcb(RELES / "reles-4-canais.kicad_pcb")
    refs = {c["ref"]: c for c in pcb["componentes"]}
    assert {"U4", "K1", "K2", "K3", "K4", "J1", "D2", "USB1"} <= set(refs)
    assert refs["K1"]["tipo"] == "rele" and refs["U4"]["tipo"] == "modulo"
    assert refs["D2"]["tipo"] == "led"
    x1, y1, x2, y2 = pcb["limites"]
    assert 80 < x2 - x1 < 95 and 80 < y2 - y1 < 95  # placa de ~86 x 86 mm
    assert len(pcb["contorno"]) > 4
    assert pcb["pistas"] and pcb["vias"] and pcb["furos"]
    # todos os componentes ficam dentro dos limites da placa (com margem para a antena)
    for c in pcb["componentes"]:
        assert x1 - 10 < c["x"] < x2 + 10 and y1 - 10 < c["y"] < y2 + 10


def test_pcb_blink():
    pcb = kicad_pcb.parse_pcb(EX / "blink" / "blink.kicad_pcb")
    assert pcb["limites"] == [100.0, 96.0, 150.0, 132.0]
    refs = {c["ref"]: c for c in pcb["componentes"]}
    d1 = refs["D1"]
    assert d1["rot"] == 180 and d1["tipo"] == "led"
    pads = {p["n"]: (p["x"], p["y"]) for p in d1["pads"]}
    # pad 1 (K) está em x = -0.7875 no footprint; rodado 180 graus fica à direita
    assert pads["1"] == pytest.approx((138 + 0.7875, 126.5))
    assert pads["2"] == pytest.approx((138 - 0.7875, 126.5))
