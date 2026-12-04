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
    assert set(nl.components) == {"U1", "R1", "D1", "J1", "J2"}
    u1 = nl.components["U1"]
    assert nl.components["J1"].pins["1"].net == "/LED_EXT"
    assert u1.pins["26"].net == "/LED_EXT"
    assert u1.pins["24"].name == "IO2"
    assert u1.pins["24"].net == "/LED_STATUS"
    assert nl.components["R1"].pins["1"].net == "/LED_STATUS"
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


def test_flags_hide():
    assert sexpr.has_flag(sexpr.parse("(pin hide)"), "hide")
    assert sexpr.has_flag(sexpr.parse("(pin (hide yes))"), "hide")
    assert not sexpr.has_flag(sexpr.parse("(pin (hide no))"), "hide")


def _rotated_example(tmp_path, ang, mir):
    """Exemplo com o D1 rodado/espelhado e os fios ligados onde o KiCad põe os pinos."""
    import re

    s = re.sub(
        r'\(symbol \(lib_id "Device:LED"\) \(at [\d.]+ [\d.]+ \d+\)',
        f'(symbol (lib_id "Device:LED") (at 140 140 {ang}){" (mirror " + mir + ")" if mir else ""}',
        EXAMPLE.read_text(),
    )
    a = kicad._transform(3.81, 0, 140, 140, ang, mir)
    k = kicad._transform(-3.81, 0, 140, 140, ang, mir)
    s = s.replace("(wire (pts (xy 129.54 100) (xy 129.54 102.87))", f"(wire (pts (xy 129.54 100) (xy {a[0]:.2f} {a[1]:.2f}))")
    s = s.replace("(wire (pts (xy 129.54 110.49) (xy 129.54 114.3))", f"(wire (pts (xy {k[0]:.2f} {k[1]:.2f}) (xy 129.54 114.3))")
    p = tmp_path / f"r{ang}{mir}.kicad_sch"
    p.write_text(s)
    return p


@pytest.mark.skipif(kicad.find_kicad_cli() is None, reason="kicad-cli não instalado")
@pytest.mark.parametrize("ang", [0, 90, 180, 270])
@pytest.mark.parametrize("mir", [None, "x", "y"])
def test_rotacao_espelho_igual_ao_kicad(tmp_path, ang, mir):
    nl = kicad.load(_rotated_example(tmp_path, ang, mir), use_kicad_cli=True)
    assert nl.components["D1"].pins["1"].net == "GND"
    assert nl.components["D1"].pins["2"].net == nl.components["R1"].pins["2"].net


def test_contorno_com_cantos_bezier(tmp_path):
    # Edge.Cuts com cantos arredondados em gr_curve (Bézier), como desenha o KiCad 10,
    # e um rasgo interno: o contorno é o retângulo de 100 mm, não o rasgo.
    from pcbsim.kicad_pcb import parse_pcb

    k = 2.761424
    linhas = [
        (5, 0, 95, 0), (100, 5, 100, 95), (95, 100, 5, 100), (0, 95, 0, 5),
    ]
    curvas = [
        ((95, 0), (95 + k, 0), (100, 5 - k), (100, 5)),
        ((100, 95), (100, 95 + k), (95 + k, 100), (95, 100)),
        ((5, 100), (5 - k, 100), (0, 95 + k), (0, 95)),
        ((0, 5), (0, 5 - k), (5 - k, 0), (5, 0)),
    ]
    g = []
    for x1, y1, x2, y2 in linhas:
        g.append(f'(gr_line (start {x1} {y1}) (end {x2} {y2}) (layer "Edge.Cuts"))')
    for c in curvas:
        pts = " ".join(f"(xy {x} {y})" for x, y in c)
        g.append(f'(gr_curve (pts {pts}) (layer "Edge.Cuts"))')
    g.append('(gr_rect (start 60 40) (end 98 43) (layer "Edge.Cuts"))')
    pcb = tmp_path / "p.kicad_pcb"
    pcb.write_text('(kicad_pcb (version 20240108) (general (thickness 1.6))\n' + "\n".join(g) + ")\n")
    d = parse_pcb(pcb)
    xs = [p[0] for p in d["contorno"]]
    ys = [p[1] for p in d["contorno"]]
    assert (min(xs), max(xs), min(ys), max(ys)) == pytest.approx((0, 100, 0, 100), abs=1e-6)
    assert len(d["recortes"]) == 1
