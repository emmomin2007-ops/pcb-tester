"""Grelha térmica: balanço de energia, aleta (solução analítica), cobre e sobreposição."""

import math
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")

from pcbsim import grelha_termica as gt  # noqa: E402

EX = Path(__file__).resolve().parent.parent / "examples"


def _placa(tmp_path: Path, w: float, h: float, pads: list[tuple[str, float, float, float, float]], zona: bool = False, cu_mm: float | None = None) -> Path:
    """Placa retangular w×h mm com pads SMD (ref, x, y, largura, altura) em F.Cu."""
    stack = ""
    if cu_mm is not None:
        stack = f'(setup (stackup (layer "F.Cu" (type "copper") (thickness {cu_mm})) (layer "B.Cu" (type "copper") (thickness {cu_mm}))))'
    fps = "\n".join(
        f'(footprint "Teste:P" (layer "F.Cu") (at {x} {y}) (property "Reference" "{ref}") '
        f'(pad "1" smd rect (at 0 0) (size {pw} {ph}) (layers "F.Cu") (net 1 "N")))'
        for ref, x, y, pw, ph in pads
    )
    z = ""
    if zona:
        z = (f'(zone (net 2) (net_name "GND") (layer "B.Cu") (filled_polygon (layer "B.Cu") '
             f'(pts (xy 0 0) (xy {w} 0) (xy {w} {h}) (xy 0 {h}))))')
    texto = f"""(kicad_pcb (version 20221018) (generator teste)
(general (thickness 1.6))
(layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))
{stack}
(net 0 "") (net 1 "N") (net 2 "GND")
(gr_rect (start 0 0) (end {w} {h}) (layer "Edge.Cuts") (width 0.1))
{fps}
{z}
)"""
    p = tmp_path / "placa.kicad_pcb"
    p.write_text(texto, encoding="utf-8")
    return p


def test_balanco_de_energia(tmp_path):
    g = gt.construir(_placa(tmp_path, 40, 30, [("R1", 10, 10, 2, 2), ("R2", 30, 20, 2, 2)]))
    s = g.resolver({"R1": 0.2, "R2": 0.1})
    # Em regime permanente, o que sai para o ar é o que as peças dissipam.
    assert float((g.g_ar * s.campo).sum()) == pytest.approx(0.3, rel=1e-4)


def test_aleta_comprida_bate_com_a_formula(tmp_path):
    """Tira de FR4 sem cobre, calor numa ponta: ΔT0 = P / (w·√(2·h·k·t)) (aleta infinita)."""
    w, L, P = 4.0, 200.0, 0.05
    g = gt.construir(_placa(tmp_path, L, w, [("R1", 0.25, w / 2, 0.5, w)], cu_mm=0.0), passo_mm=0.5)
    s = g.resolver({"R1": P})
    t = 1.6e-3
    esperado = P / (w * 1e-3 * math.sqrt(2 * gt.H_CONV * gt.K_FR4 * t))
    assert s.placa["R1"] == pytest.approx(esperado, rel=0.05)
    # Decai com e^(−x/λ), λ = √(k·t / 2h).
    lam = math.sqrt(gt.K_FR4 * t / (2 * gt.H_CONV)) * 1e3  # mm
    col = int(3 * lam / g.h)
    assert float(s.campo[g.ny // 2, col]) == pytest.approx(esperado * math.exp(-(col + 0.5) * g.h / lam), rel=0.08)


def test_plano_de_cobre_espalha_o_calor(tmp_path):
    a = tmp_path / "a"
    b = tmp_path / "b"
    a.mkdir()
    b.mkdir()
    sem = gt.construir(_placa(a, 50, 50, [("U1", 25, 25, 3, 3)])).resolver({"U1": 0.5})
    com = gt.construir(_placa(b, 50, 50, [("U1", 25, 25, 3, 3)], zona=True)).resolver({"U1": 0.5})
    assert com.placa["U1"] < 0.5 * sem.placa["U1"]


def test_vizinhas_por_sobreposicao(tmp_path):
    g = gt.construir(_placa(tmp_path, 40, 30, [("R1", 10, 15, 2, 2), ("R2", 14, 15, 2, 2), ("R3", 35, 15, 2, 2)]))
    so = g.resolver({"R1": 0.25})
    assert so.outros["R1"] == pytest.approx(0.0, abs=1e-6)
    # O que a R1 faz nos pads da R2 é o mesmo que a R2 faz nos da R1 (G simétrica).
    r12 = so.placa["R2"] / 0.25
    so2 = g.resolver({"R2": 0.25})
    assert so2.placa["R1"] / 0.25 == pytest.approx(r12, rel=1e-3)
    ambas = g.resolver({"R1": 0.25, "R2": 0.25})
    assert ambas.outros["R1"] == pytest.approx(0.25 * r12, rel=1e-3)
    # A R3, longe, aquece menos a R1 do que a R2, ao lado.
    r13 = g.resolver({"R3": 0.25}).placa["R1"] / 0.25
    assert r13 < 0.5 * r12


def test_stackup_e_mapa(tmp_path):
    g = gt.construir(_placa(tmp_path, 20, 10, [("R1", 5, 5, 1, 1)], cu_mm=0.07))
    assert not g.notas  # com stackup não há nota
    m = g.resolver({"R1": 0.1}).mapa(25.0)
    assert (m["nx"], m["ny"]) == (len(m["t"][0]), len(m["t"]))
    assert m["max_c"] > m["min_c"] >= 25.0


def test_termica_com_grelha_no_exemplo():
    """Na placa do blink, a câmara térmica soma o aquecimento das vizinhas e dá o mapa."""
    from pcbsim import cli, kicad

    sch = EX / "blink" / "blink.kicad_sch"
    nl = kicad.load(sch, use_kicad_cli=False)
    amb, _, pcb, usada = cli._build(nl, sch)
    assert amb.termica.pcb == pcb
    sol = amb.dc.resolver({g: "1" for g in amb.energia.consumo_gpio}, None, None)
    sozinhas = amb.termica.calcular(sol, grelha=False)
    com = amb.termica.calcular(sol)
    assert amb.termica.ultima is not None
    for ref, d in com.items():
        if d.get("t_c") is not None:
            assert d["t_c"] >= sozinhas[ref]["t_c"] - 1e-9
            assert "t_placa_c" in d
