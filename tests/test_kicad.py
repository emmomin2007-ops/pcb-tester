from pathlib import Path

import pytest

from pcbsim import kicad, sexpr

EXAMPLE = Path(__file__).parent.parent / "examples" / "blink" / "blink.kicad_sch"


def test_sexpr_basico():
    t = sexpr.parse('(a "b c" (d 1 2) (e "x\\"y"))')
    assert t == ["a", "b c", ["d", "1", "2"], ["e", 'x"y']]
    assert sexpr.value(t, "d") == "1"


def test_transform_rotacao():
    # pino em (0, 3.81) de uma resistência rodada 90 graus fica à esquerda
    assert kicad._transform(0, 3.81, 100, 100, 90, None) == pytest.approx((96.19, 100))
    assert kicad._transform(0, 3.81, 100, 100, 0, None) == pytest.approx((100, 96.19))
    assert kicad._transform(3.81, 0, 100, 100, 0, "y") == pytest.approx((96.19, 100))


def test_exemplo_blink_leitor_proprio():
    nl = kicad.load(EXAMPLE, use_kicad_cli=False)
    assert set(nl.components) == {"U1", "R1", "D1"}
    u1 = nl.components["U1"]
    assert u1.pins["24"].name == "IO2"
    assert u1.pins["24"].net == "LED_STATUS"
    assert nl.components["R1"].pins["1"].net == "LED_STATUS"
    # resistência -> ânodo do LED
    assert nl.components["R1"].pins["2"].net == nl.components["D1"].pins["2"].net
    assert nl.components["D1"].pins["1"].net == "GND"
    assert u1.pins["1"].net == "GND"
    assert u1.pins["2"].net == "+3V3"


@pytest.mark.skipif(kicad.find_kicad_cli() is None, reason="kicad-cli não instalado")
def test_leitor_proprio_igual_ao_kicad_cli():
    ours = kicad.load(EXAMPLE, use_kicad_cli=False)
    theirs = kicad.load(EXAMPLE, use_kicad_cli=True)

    def groups(nl):
        return sorted(sorted(f"{r}.{p}" for r, p in m) for m in nl.nets.values())

    assert groups(ours) == groups(theirs)
    named = {n for n in ours.nets if not n.startswith(("Net-", "unconnected-"))}
    assert named <= set(theirs.nets)
